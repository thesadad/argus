"""packaging/build.py: which identity signs the Mac app, and what it signs (no keychain, codesign or build needed)."""
import importlib.util
import os
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "argus_build", Path(__file__).resolve().parent.parent / "packaging" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

LISTING = """  1) 1111111111111111111111111111111111111111 "Developer ID Application: Example Org (TEAM000001)"
  2) 2222222222222222222222222222222222222222 "Apple Development: dev@example.com (ABCDE12345)"
  3) 3333333333333333333333333333333333333333 "Apple Development: other@example.com (FGHIJ67890)"
     3 valid identities found
"""
IDS = build.signing_identities(LISTING)
MACHO = b"\xcf\xfa\xed\xfe" + bytes(28)


def test_reads_each_valid_identity():
    assert [sha for sha, _ in IDS] == ["1" * 40, "2" * 40, "3" * 40]
    assert IDS[1][1] == "Apple Development: dev@example.com (ABCDE12345)"


def test_signs_with_the_first_apple_development_identity():
    assert build.pick_identity("", IDS) == "2" * 40


def test_without_an_apple_development_identity_the_app_stays_ad_hoc():
    assert build.pick_identity("", build.signing_identities("     0 valid identities found\n")) is None
    assert build.pick_identity("", IDS[:1]) is None  # a Developer ID identity is used only when you name it


def test_argus_sign_identity_picks_by_hash_or_name_or_ad_hoc():
    assert build.pick_identity("3" * 40, IDS) == "3" * 40
    assert build.pick_identity("Developer ID Application", IDS) == "1" * 40
    assert build.pick_identity("other@example.com", IDS) == "3" * 40
    assert build.pick_identity("-", IDS) is None


def test_an_unknown_identity_stops_the_build_without_printing_it():
    with pytest.raises(SystemExit) as stop:
        build.pick_identity("someone@example.com", IDS)
    assert "someone@example.com" not in str(stop.value)


def test_codesign_messages_never_show_a_certificate_name():
    msg = ('Warning: unable to build chain to self-signed root for signer '
           '"Apple Development: dev@example.com (ABCDE12345)"')
    assert "dev@example.com" not in build._redact(msg) and "ABCDE12345" not in build._redact(msg)
    assert build._redact("Authority=Apple Root CA") == "Authority=Apple Root CA"


def test_finds_mach_o_files_but_not_java_classes(tmp_path):
    thin, fat, java, text = (tmp_path / n for n in ("thin", "fat", "Main.class", "notes.txt"))
    thin.write_bytes(MACHO)
    fat.write_bytes(b"\xca\xfe\xba\xbe\x00\x00\x00\x02" + bytes(24))
    java.write_bytes(b"\xca\xfe\xba\xbe\x00\x00\x00\x41" + bytes(24))  # a class file for Java 21
    text.write_text("hello")
    assert [build._is_macho(p) for p in (thin, fat, java, text)] == [True, True, False, False]


def test_signs_nested_code_once_and_frameworks_before_the_app(tmp_path):
    app = tmp_path / "Argus.app" / "Contents"
    fw = app / "Frameworks" / "Python.framework"
    for p in (app / "MacOS" / "Argus", app / "Frameworks" / "lib.so", fw / "Versions" / "3.12" / "Python"):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(MACHO)
    (app / "Frameworks" / "data.json").write_text("{}")
    (app / "Resources").mkdir()
    try:  # PyInstaller's links between Resources and Frameworks
        os.symlink("../Frameworks/lib.so", app / "Resources" / "lib.so")
        os.symlink("../Frameworks/Python.framework", app / "Resources" / "Python.framework")
        os.symlink("3.12", fw / "Versions" / "Current")
    except OSError:
        pytest.skip("this system can't make symlinks")
    files, bundles = build._nested_code(tmp_path / "Argus.app")
    assert sorted(files) == [app / "Frameworks" / "Python.framework" / "Versions" / "3.12" / "Python",
                             app / "Frameworks" / "lib.so"]
    assert bundles == [fw / "Versions" / "3.12"]
