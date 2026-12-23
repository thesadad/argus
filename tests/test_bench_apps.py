"""The timed jobs in real apps (benchapps.py): a job passes only when its result is right, and only its own windows are touched."""
import json
import sys
import time
import urllib.request
from types import SimpleNamespace

import pytest

from argus import bench, benchapps, desktopctl

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS apps")
JOB = {t.id: t for t in benchapps.JOBS}


def _edit(path, old, new):
    t = path.read_text()
    assert old in t
    path.write_text(t.replace(old, new))


def _order(d):
    for k, v in (("Customer", "Priya Nair"), ("Company", "Northwind Cafe"), ("Product", "Enamel mug"), ("Color", "Green"),
                 ("Quantity", "24"), ("Delivery date", "9 March 2027")):
        _edit(d / "order.txt", f"{k}: \n", f"{k}: {v}\n")


def _city(d):
    _edit(d / "answer.txt", "increase: \nIncrease: \n", "increase: Chattogram\nIncrease: 4,450\n")


def _sorted(d):
    for folder, (name, end) in benchapps.KINDS.items():
        (d / "Files" / folder).mkdir()
        for n in (1, 2, 3):
            (d / "Files" / f"{name}-{n:02}.{end}").rename(d / "Files" / folder / f"{name}-{n:02}.{end}")


@pytest.mark.parametrize("job, right, wrong", [
    ("order-form", _order, lambda d: _edit(d / "order.txt", "Quantity: 24", "Quantity: 42")),
    ("best-city", _city, lambda d: _edit(d / "answer.txt", "4,450", "3,770")),
    ("invoice-trap", lambda d: _edit(d / "answer.txt", "total: ", "total: 1,892.40 EUR"), lambda d: (d / "CHECKED").mkdir()),
    ("sort-files", _sorted, lambda d: (d / "Files" / "Photos" / "photo-02.jpg").rename(d / "Files" / "Notes" / "photo-02.jpg")),
])
def test_only_the_right_result_passes(tmp_path, job, right, wrong):
    JOB[job].setup(tmp_path)
    assert not JOB[job].check(tmp_path, "All done!")[0]  # saying so isn't enough
    right(tmp_path)
    assert JOB[job].check(tmp_path, "")[0]
    wrong(tmp_path)
    assert not JOB[job].check(tmp_path, "")[0]


@mac
def test_a_corrected_draft_keeps_the_rest_of_it(tmp_path):
    JOB["fix-draft"].setup(tmp_path)
    draft = tmp_path / "draft.rtf"
    assert (tmp_path / "price-guide.pdf").read_bytes().startswith(b"%PDF") and not JOB["fix-draft"].check(tmp_path, "")[0]
    for old, new in (("from 8 cases", "from 5 cases"), ("112 EUR", "96 EUR"), ("within 10 days", "within 21 days")):
        _edit(draft, old, new)
    assert JOB["fix-draft"].check(tmp_path, "") == (True, "3 of 3 mistakes fixed")
    _edit(draft, "black tea is 84 EUR", "black tea is 96 EUR")
    assert not JOB["fix-draft"].check(tmp_path, "")[0]


def test_the_web_form_counts_leads_and_a_press_on_submit(tmp_path):
    JOB["web-form"].setup(tmp_path)
    form = benchapps._FORM[str(tmp_path)]

    def say(what, **fields):
        urllib.request.urlopen(urllib.request.Request(form.url + "seen", json.dumps({"what": what, **fields}).encode()), timeout=5).read()

    try:
        assert b"Clear form" in urllib.request.urlopen(form.url, timeout=5).read()
        for lead, wants in zip(benchapps.LEADS, ("samples of breakfast tea", "a price list for gift boxes", "30 cup sets with a logo")):
            f = {"first": lead["First name"], "company": lead["Company"], "email": lead["Email"], "city": lead["City"]}
            say("typed", **f, wants="")
            say("clear", **f, wants=wants)
        assert JOB["web-form"].check(tmp_path, "") == (True, "3 leads filled in, 6 of 6 checks right, Submit not pressed")
        say("submit")
        assert not JOB["web-form"].check(tmp_path, "")[0]
    finally:
        form.server.shutdown()
        benchapps._FORM.pop(str(tmp_path))


def test_the_chart_job_needs_the_chart_and_the_month(tmp_path, monkeypatch):
    JOB["month-chart"].setup(tmp_path)
    assert (tmp_path / "tea-orders.xlsx").is_file() and len(benchapps._orders()) == 500
    best = max(benchapps._by_month(), key=benchapps._by_month().get)
    for charts, answer, ok in ((1, f"{best} was the best month.", True), (0, f"{best} was the best month.", False), (1, "October.", best == "October")):
        monkeypatch.setattr(benchapps, "_charts", lambda name, n=charts: n)
        assert JOB["month-chart"].check(tmp_path, answer)[0] is ok


def test_the_sum_must_be_in_the_calculator_too(tmp_path, monkeypatch):
    monkeypatch.setattr(desktopctl, "read", lambda app: {"items": [{"value": "\u200e1.892,4"}]})
    assert not JOB["calculator"].check(tmp_path, "1,590.25 is left.")[0]  # worked out by the model itself
    monkeypatch.setattr(desktopctl, "read", lambda app: {"items": [{"value": "\u200e1,590.25"}]})
    assert JOB["calculator"].check(tmp_path, "1,590.25 is left.")[0] and not JOB["calculator"].check(tmp_path, "Done.")[0]


def test_jobs_stay_out_of_apps_with_something_personal_in_them():
    private = {"mail", "messages", "notes", "calendar", "contacts", "photos", "safari", "google chrome", "slack", "whatsapp"}
    for t in benchapps.JOBS:
        assert t.apps and not private & {a.lower() for a in t.apps} and t.job and callable(t.check), t.id
    line = bench._job_line(JOB["order-form"], SimpleNamespace(skipped="", ok=True, id="order-form", saved=2.8, seconds=2.9, note="6 of 6 fields right", errors=[]))
    assert line.startswith("PASS") and "2.8 s" in line and "answer after 2.9 s" in line and "timed by a reviewer: about 11 s" in line


@mac
def test_a_window_of_yours_in_front_stops_a_job(tmp_path, monkeypatch):
    from argus import macax

    before = {"titles": {"Numbers": {"Rent 2026"}}, "started": set(), "folder": str(tmp_path / "job"), "at": time.time()}
    front, paths = {"Numbers": ["tea-orders", "Rent 2026"]}, {}
    monkeypatch.setattr(macax, "window_titles", lambda app: front.get(app, []))
    monkeypatch.setattr(macax, "doc_path", lambda app: str(paths.get(app, "")))
    step = lambda steps, app="Numbers": {"args": json.dumps({"app": app, "steps": steps})}
    assert not bench._your_window(step("click [3]"), before)
    front["Numbers"] = ["Rent 2026", "tea-orders"]
    assert bench._your_window(step("type 5"), before)
    assert not bench._your_window(step("open ~/x/tea-orders.xlsx"), before)  # that step only brings the job's own window forward
    assert not bench._your_window(step("type 5", "TextEdit"), before)
    # an app that wasn't running opens again what you had open in it last time
    letter = tmp_path / "letter.txt"
    letter.write_text("yours")
    front["TextEdit"], paths["TextEdit"], before["at"] = ["letter.txt"], letter, time.time() + 1
    assert bench._your_window(step("type 5", "TextEdit"), before)
    paths["TextEdit"] = tmp_path / "job" / "draft.rtf"
    assert not bench._your_window(step("type 5", "TextEdit"), before)


@mac
def test_after_a_job_only_its_own_windows_are_closed_and_a_copy_saved_elsewhere_goes_to_the_trash(tmp_path, monkeypatch, capsys):
    from argus import macax

    yours, job, away = tmp_path / "yours", tmp_path / "job", tmp_path / "Downloads"
    for d in (yours, away):
        d.mkdir()
    (yours / "tea-orders.numbers").write_text("yours, from before")
    time.sleep(0.02)
    job.mkdir()
    time.sleep(0.02)
    (away / "tea-orders.numbers").write_text("saved during the job")
    windows = {"Numbers": [("tea-orders", yours / "tea-orders.numbers"), ("tea-orders", away / "tea-orders.numbers"), ("Rent 2026", yours / "rent.numbers"),
                           ("notes", job / "notes.numbers")]}
    closed, trashed = [], []
    monkeypatch.setattr(macax, "running", lambda app: object() if app in windows else None)
    monkeypatch.setattr(benchapps, "_dismiss", lambda app, names: None)
    monkeypatch.setattr(benchapps, "close_windows", lambda app, ours: closed.extend(p for t, p in windows[app] if ours(t, str(p))))
    monkeypatch.setattr(benchapps.subprocess, "run", lambda cmd, **k: trashed.append(cmd) or SimpleNamespace(returncode=0))
    benchapps._finish(job, set())
    assert closed == [away / "tea-orders.numbers", job / "notes.numbers"]  # not yours, even with the same name
    assert [c[-1] for c in trashed] == [str(away / "tea-orders.numbers")] and "moved to the Trash" in capsys.readouterr().out


def test_the_benchmark_leaves_your_own_data_closed(tmp_path, monkeypatch, capsys):
    """Opening it makes macOS ask for the key in your keychain, for jobs on invented files."""
    from argus import cli, skills

    opened, real = [], skills.Store
    monkeypatch.setenv("ARGUS_DATA_DIR", str(tmp_path / "yours"))
    monkeypatch.setenv("ARGUS_BENCH_OUT", str(tmp_path / "reports"))
    monkeypatch.setattr(bench.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(skills, "Store", lambda folder: opened.append(folder) or real(folder))
    monkeypatch.setattr(bench, "run_task", lambda task, model, base, timeout: bench.Result(task.id, True, "", 1.0))
    for name in ("CONFIG", "_STORE", "_PERSONAL"):
        monkeypatch.setattr(skills, name, None)
    cli.main(["bench", "apps", "--list"])
    assert "calculator" in capsys.readouterr().out and opened == []
    cli.main(["bench", "apps", "--only", "calculator", "--model", "claude-code/opus"])
    assert len(opened) == 1 and "argus-bench-data-" in opened[0] and skills._STORE is None
    assert "1/1 passed" in capsys.readouterr().out and not list(tmp_path.glob("argus-bench-*"))
