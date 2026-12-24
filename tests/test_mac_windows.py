"""Working in Mac windows through Accessibility (macax.py): selecting, sheets, saving, long lists, apps that say little.
A stand-in app answers instead of a real one: no windows, no keys."""
import contextlib
import os
import sys
import time

from types import SimpleNamespace

import pytest

from argus import desktopctl, screenctl

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility (pyobjc)")


class El:
    """A control as Accessibility tells about it: attributes without "AX", what can be done with it and what can be set."""

    def __init__(self, role, *kids, acts=(), can=(), does=None, sets=None, **attrs):
        self.a = {"AXRole": role, "AXEnabled": True, **{f"AX{k}": v for k, v in attrs.items()}}
        self.acts, self.can, self.does, self.sets, self.log = list(acts), {f"AX{c}" for c in can}, does, sets, []
        self.gone, self.code = False, 0  # code: what macOS answers after doing something to it
        self.put(*kids)

    def put(self, *kids):
        self.a["AXChildren"] = list(kids)
        for k in kids:
            k.a["AXParent"] = self
        return self


class Access:
    """The part of macOS Accessibility that macax uses, over El."""
    kAXValueCFRangeType = 4

    def __init__(self, app):
        self.app = app

    def AXUIElementCreateApplication(self, pid):
        return self.app

    def AXUIElementCreateSystemWide(self):
        return El("AXSystemWide", FocusedApplication=self.app, FocusedUIElement=self.app.a.get("AXFocusedUIElement"))

    def AXUIElementSetMessagingTimeout(self, el, seconds):
        return 0

    def AXUIElementGetPid(self, el, _):
        return 0, 200

    def AXUIElementCopyAttributeValue(self, el, attr, _):
        return (0, el.a[attr]) if el is not None and el.a.get(attr) is not None else (-25212, None)

    def AXUIElementCopyMultipleAttributeValues(self, el, attrs, options, _):
        return (-25202, None) if el.gone else (0, [el.a.get(a) for a in attrs])

    def AXUIElementSetAttributeValue(self, el, attr, value):
        if attr not in el.can:
            return -25205
        el.a[attr] = value
        el.log.append((attr[2:], value))
        if el.sets:
            el.sets(attr[2:], value)
        return 0

    def AXUIElementPerformAction(self, el, act):
        if act not in el.acts:
            return -25206
        el.log.append(act)
        if el.does:
            el.does(act)
        return el.code

    def AXUIElementCopyActionNames(self, el, _):
        return 0, el.acts

    def AXUIElementIsAttributeSettable(self, el, attr, _):
        return 0, attr in el.can

    def AXValueCreate(self, kind, value):
        return value


class Running:
    def __init__(self, pid=200, name="Desk", bundle="test.desk", policy=0):
        self.pid, self.name, self.bundle, self.policy = pid, name, bundle, policy

    def processIdentifier(self):
        return self.pid

    def localizedName(self):
        return self.name

    def bundleIdentifier(self):
        return self.bundle

    def bundleURL(self):
        return None

    def activationPolicy(self):
        return self.policy

    def isTerminated(self):
        return False


class Clock:
    """Time that passes only by waiting, so a test needn't."""

    def __init__(self):
        self.now = time.time()

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Keys:
    """Notes the keys that would be pressed."""

    def __init__(self):
        self.sent = []

    def key(self, combo):
        self.sent.append(f"<{combo}>")

    def type_text(self, text):
        self.sent.append(text)

    def secure_input(self):
        return False

    def locked(self):
        return False


@pytest.fixture
def mac(monkeypatch):
    """mac(window, …) puts these windows in the app "Desk", in front and with the keyboard. Returns (macax, the app)."""
    from argus import macax

    def show(*windows, **attrs):
        app = El("AXApplication", *windows, Windows=list(windows), FocusedWindow=windows[0] if windows else None,
                 MainWindow=windows[0] if windows else None, **attrs)
        monkeypatch.setattr(macax, "AS", Access(app))
        return macax, app

    monkeypatch.setattr(macax, "running", lambda app: Running())
    monkeypatch.setattr(macax, "front_pid", lambda: 200)
    monkeypatch.setattr(macax, "keyboard_pid", lambda: 200)
    monkeypatch.setattr(macax, "busy", lambda: False)
    monkeypatch.setattr(macax, "_SHOWN", {})
    macax._CACHE.clear()
    macax._TYPED.clear()
    desktopctl._MENUS.clear()
    screenctl.reset()
    yield show
    macax._SHOWN.clear()


def text(words, **k):
    return El("AXStaticText", Value=words, **k)


def file_row(name, **k):
    """A file in a list, as Finder has it: the row can be selected, the name in it opens the file."""
    return El("AXRow", El("AXCell", text(name, acts=["AXOpen"]), acts=["AXOpen"]), can=["Selected"], Selected=False, **k)


def files(*names):
    return El("AXOutline", *(rows := [file_row(n) for n in names]), Rows=rows, SelectedRows=[], can=["SelectedRows", "Focused"],
              Position=(0.0, 0.0), Size=(600.0, 400.0))


# --------------------------------------------------------------------------- clicking

def test_a_plain_click_on_a_file_selects_it_and_only_a_double_click_opens_it(mac):
    box = files("notes.txt", "tool.command")
    macax, _ = mac(El("AXWindow", box, Title="Files"))
    macax.read("Desk")
    row = box.a["AXChildren"][1]
    name = row.a["AXChildren"][0].a["AXChildren"][0]
    assert macax.click("Desk", "0.0.1.0.0") == "selected"
    assert row.a["AXSelected"] is True and "AXOpen" not in name.log + row.a["AXChildren"][0].log
    assert macax.click("Desk", "0.0.1.0.0", "double") == "opened" and name.log == ["AXOpen"]


def test_a_table_on_a_page_that_ignores_a_press_is_selected(mac):
    table = El("AXTable", acts=["AXPress"], can=["Selected"], Selected=False, Description="Orders")
    macax, _ = mac(El("AXWindow", El("AXLayoutArea", table), Title="Book"))
    macax.read("Desk")
    assert macax.click("Desk", "0.0.0") == "selected" and table.a["AXSelected"] is True


def sheet(rows=4, columns=3):
    """A spreadsheet's table: pressing a cell goes into its text, a click selects it."""
    lines = [El("AXRow", *(El("AXCell", Value=f"{r},{c}", acts=["AXPress"]) for c in range(columns))) for r in range(rows)]
    return El("AXTable", *lines, acts=["AXPress"], can=["SelectedCells"], Position=(0.0, 0.0), Size=(300.0, 100.0))


def cell(table, row, column):
    return table.a["AXChildren"][row].a["AXChildren"][column]


def test_a_click_on_a_sheets_cell_selects_it_so_that_typing_replaces_what_is_there(mac):
    t = sheet()
    macax, _ = mac(El("AXWindow", El("AXLayoutArea", t), Title="Book"))
    macax.read("Desk")
    assert macax.click("Desk", "0.0.0.2.1") == "selected"
    assert t.a["AXSelectedCells"] == [cell(t, 2, 1)] and cell(t, 2, 1).log == []
    assert macax.click("Desk", "0.0.0.2.1", "double") == "opened" and cell(t, 2, 1).log == ["AXPress"]


def test_a_block_of_cells_goes_where_a_person_would_type_it(mac, monkeypatch):
    t, keys = sheet(), Keys()
    macax, app = mac(El("AXWindow", El("AXLayoutArea", t), Title="Book"))
    monkeypatch.setattr(screenctl, "platform", lambda: keys)
    t.sets = lambda attr, value: keys.sent.append(f"[{value[0].a['AXValue']}]")
    app.a["AXFocusedUIElement"] = t
    t.a["AXSelectedCells"] = [cell(t, 1, 1)]
    assert macax.type_text("Desk", "Tea\t4\nMilk\t2") == "typed"
    # the second row starts below the first cell, not in the sheet's first column, and the last cell is finished too
    assert keys.sent == ["Tea", "<tab>", "4", "<return>", "[2,1]", "Milk", "<tab>", "2", "<return>"]
    keys.sent.clear()
    assert macax.type_text("Desk", "Tea") == "typed" and keys.sent == ["Tea"]  # one cell: return is up to the model


def test_the_keyboard_leaves_a_side_panels_field_when_something_on_the_page_is_clicked(mac):
    t = sheet()
    field = El("AXTextField", Value="Total", Description="Name")
    page = El("AXLayoutArea", t, can=["Focused"])
    macax, app = mac(El("AXWindow", page, El("AXGroup", field), Title="Book"), FocusedUIElement=field)
    page.sets = lambda attr, value: app.a.update(AXFocusedUIElement=page)
    macax.read("Desk")
    macax.click("Desk", "0.0.0.1.0")
    assert app.a["AXFocusedUIElement"] is page and page.log == [("Focused", True)]
    app.a["AXFocusedUIElement"] = cell(t, 1, 0)
    macax.click("Desk", "0.0.0.2.0")
    assert page.log == [("Focused", True)]  # it was in the sheet already


# --------------------------------------------------------------------------- selecting by name

def names_of(rows):
    return [r.a["AXChildren"][0].a["AXChildren"][0].a["AXValue"] for r in rows]


def test_things_in_a_list_are_selected_by_what_they_say(mac):
    side, box = files("Desktop", "Documents"), files("photo-01.jpg", "Notes.txt", "photo-02.jpg", "invoice 7.pdf")
    side.a["AXSize"] = (120.0, 400.0)
    macax, _ = mac(El("AXWindow", side, box, Title="Files"))
    assert macax.select("Desk", ["photo-*"]) == "Selected 2 items"
    assert names_of(box.a["AXSelectedRows"]) == ["photo-01.jpg", "photo-02.jpg"]
    assert macax.select("Desk", ["notes", "Invoice 7.pdf"]) == "Selected 2 items"  # endings and capitals don't matter
    assert names_of(box.a["AXSelectedRows"]) == ["Notes.txt", "invoice 7.pdf"]
    assert macax.select("Desk", ["Documents"]) == "Selected 1 item" and names_of(side.a["AXSelectedRows"]) == ["Documents"]
    with pytest.raises(macax.AXFail, match="It shows: .*photo-01.jpg"):
        macax.select("Desk", ["photo-01.jpg", "holiday.png"])  # all of them or none


def test_words_in_a_text_are_selected_even_after_an_emoji(mac):
    page = El("AXTextArea", Value="☕️🙂 Pay by 3 March. Pay in full.", can=["SelectedTextRange", "Focused"], Position=(0.0, 0.0), Size=(300.0, 200.0))
    macax, _ = mac(El("AXWindow", page, Title="note"), FocusedUIElement=page)
    assert macax.select("Desk", ["3 March"]) == "Selected “3 March” in the text"
    start, length = page.a["AXSelectedTextRange"]
    assert page.a["AXValue"].encode("utf-16-le")[start * 2:(start + length) * 2].decode("utf-16-le") == "3 March"
    with pytest.raises(macax.AXFail, match="2 times"):
        macax.select("Desk", ["Pay"])


# --------------------------------------------------------------------------- "saved" only when it is

@pytest.fixture
def note(mac, tmp_path, monkeypatch):
    f = tmp_path / "note.txt"
    f.write_text("before")
    os.utime(f, (time.time() - 60,) * 2)
    w = El("AXWindow", Title="note.txt", Document=f.as_uri())
    macax, app = mac(w)
    monkeypatch.setattr(macax, "time", Clock())
    monkeypatch.setattr(desktopctl, "menu_items", lambda app: [{"path": ["Ablage", "Sichern"], "keys": "cmd+s", "sub": False}])
    pressed = []
    monkeypatch.setattr(macax, "_press_menu", lambda app, path, front: pressed.append(path))
    return macax, f, w, pressed


def test_a_save_is_reported_when_the_file_on_disk_has_changed(note):
    macax, f, _, pressed = note
    check = macax.saving("Desk")
    f.write_text("after")
    assert check() == "Saved note.txt" and pressed == []


def test_a_save_key_that_went_unheard_is_done_with_the_apps_own_menu(note, monkeypatch):
    macax, f, _, pressed = note
    monkeypatch.setattr(macax, "_press_menu", lambda app, path, front: pressed.append(path) or f.write_text("after"))
    assert macax.saving("Desk")() == "Saved note.txt" and pressed == [["Ablage", "Sichern"]]


def test_a_save_that_did_not_happen_is_not_called_saved(note, monkeypatch):
    macax, f, w, _ = note
    macax._typed("Desk", "typed")
    with pytest.raises(macax.AXFail, match="isn't saved: its file on disk hasn't changed"):
        macax.saving("Desk")()
    macax._TYPED.clear()
    assert macax.saving("Desk")() == "note.txt had nothing new to save"
    w.put(El("AXSheet", text("The file was changed by another app."), El("AXButton", Title="Save Anyway")))
    with pytest.raises(macax.AXFail, match="asks first: “The file was changed by another app.”"):
        macax.saving("Desk")()
    w.put(El("AXSheet", El("AXTextField", Value="Untitled"), Identifier="save-panel"))
    with pytest.raises(macax.AXFail, match="asks under which name and where to save it"):
        macax.saving("Desk")()
    w.a["AXDocument"] = ""
    assert macax.saving("Desk") is None  # a new document: the app asks for a name, and the window shows that


def test_a_message_of_the_app_is_told_apart_from_its_windows(mac):
    box = El("AXWindow", text("“plan.pdf” couldn’t be opened."), El("AXButton", Title="OK"), Subrole="AXDialog")
    macax, _ = mac(box, El("AXWindow", Title="other.pdf", Subrole="AXStandardWindow"))
    assert macax.alert("Desk") == "“plan.pdf” couldn’t be opened."
    find = El("AXWindow", El("AXTextField"), El("AXButton", Title="Next"), Subrole="AXDialog")
    macax, _ = mac(find)
    assert macax.alert("Desk") == ""  # something to fill in: a window to work in


# --------------------------------------------------------------------------- reading

def test_a_box_to_tick_without_a_name_is_known_by_its_row(mac):
    def rows(*names):
        return [El("AXRow", El("AXCell", El("AXCheckBox", Value=0, acts=["AXPress"])), El("AXCell", text(n))) for n in names]

    box = El("AXOutline", *rows("City", "Revenue", "Date"))
    macax, _ = mac(El("AXWindow", box, Title="Book"))
    macax.read("Desk")
    box.a["AXChildren"][1].a["AXChildren"][0].a["AXChildren"][0].gone = True
    box.put(*rows("Date", "City", "Revenue"))  # the app made its list anew, in another order
    revenue = box.a["AXChildren"][2].a["AXChildren"][0].a["AXChildren"][0]
    assert macax.click("Desk", "0.0.1.0.0") == "pressed" and revenue.log == ["AXPress"]
    macax.read("Desk")
    city = box.a["AXChildren"][1]
    city.a["AXChildren"][1].a["AXChildren"][0].a["AXValue"] = "Quantity"  # the same box, now for another row
    with pytest.raises(macax.AXFail, match="changed since it was read"):
        macax.click("Desk", "0.0.1.0.0")


def test_a_long_list_is_read_where_it_is_looked_at(mac):
    rows = [file_row(f"file {n}") for n in range(500)]
    box = El("AXTable", *rows, VisibleRows=rows[200:230])
    macax, _ = mac(El("AXWindow", box, El("AXButton", Title="Share"), Title="Files"))
    t = macax.read("Desk")
    said = [i["value"] for i in t["items"] if i["role"] == "AXStaticText"]
    assert said[0] == "file 0" and said[1:] == [f"file {n}" for n in range(200, 230)]  # with the row that names the columns
    assert next(i["rows"] for i in t["items"] if i["role"] == "AXTable") == {"from": 201, "to": 230, "of": 500}
    assert macax._CACHE[desktopctl._key("Desk")]["els"]["0.0.200"] is rows[200]  # ids are places in the whole list


def test_a_big_table_leaves_room_for_the_rest_of_the_window(mac):
    macax, _ = mac(El("AXWindow", El("AXTable", *[file_row(f"file {n}") for n in range(50)]), El("AXButton", Title="Share"), Title="Files"))
    t = macax.read("Desk", max_items=60)
    assert t["items"][-1]["name"] == "Share" and len(t["items"]) <= 60
    table = next(i for i in t["items"] if i["role"] == "AXTable")
    assert table["rows"]["cut"] and table["rows"]["of"] == 50


def test_an_app_that_only_shows_boxes_is_asked_to_say_what_is_in_them(mac, monkeypatch):
    f = {"Position": (0.0, 0.0), "Size": (800.0, 600.0)}
    w = El("AXWindow", El("AXGroup", **f), Title="Page", **f)
    macax, app = mac(w)
    app.can.add("AXEnhancedUserInterface")
    app.sets = lambda attr, on: w.put(El("AXTextArea", Value="Hello", **f)) if on else None
    monkeypatch.setattr(macax, "_shown_until", lambda pid: None)
    assert [i["value"] for i in macax.read("Desk")["items"]][-1] == "Hello"
    macax.read("Desk")
    assert app.log == [("EnhancedUserInterface", True)]  # asked once
    macax.as_before()
    assert app.a["AXEnhancedUserInterface"] is False and macax._SHOWN == {}  # the app is left as it was


def test_an_app_that_describes_itself_is_not_asked(mac):
    f = {"Position": (0.0, 0.0), "Size": (800.0, 600.0)}
    macax, app = mac(El("AXWindow", El("AXTextArea", Value="Hello", **f), Title="note", **f))
    app.can.add("AXEnhancedUserInterface")
    macax.read("Desk")
    assert app.log == [] and macax._SHOWN == {}


def test_the_window_that_is_worked_in_comes_before_a_panel_next_to_it(mac):
    formula = El("AXWindow", El("AXTextField", Value="SUM(B2:B9)"), Title="Formula", Subrole="AXFormulaEditingWindow")
    book = El("AXWindow", Title="Book", Subrole="AXStandardWindow")
    macax, _ = mac(formula, book)
    assert macax.read("Desk")["title"] == "Book" and macax.window_titles("Desk") == ["Book", "Formula"]


def test_a_tip_about_a_button_is_not_the_window(mac):
    """Such a tip hung over an app's window and was read as if it were all there is."""
    page = El("AXWindow", El("AXTextArea", Value="Hello"), Title="Page", Subrole="AXStandardWindow", Main=True)
    macax, _ = mac(El("AXWindow", Title="org.example.Desk", Subrole="AXUnknown"), page)
    assert macax.read("Desk")["title"] == "Page" and macax.window_titles("Desk") == ["Page", "org.example.Desk"]
    macax, _ = mac(El("AXWindow", Title="Splash", Subrole="AXUnknown"))  # an app that has nothing else to show
    assert macax.read("Desk")["title"] == "Splash"
    tools = El("AXWindow", Title="Tools", Subrole="AXFloatingWindow")
    macax, _ = mac(tools, El("AXWindow", Title="Drawn by the app itself", Subrole="AXUnknown"))
    assert macax.window_titles("Desk") == ["Drawn by the app itself", "Tools"]


# --------------------------------------------------------------------------- menus, keys, apps

def test_a_menu_item_that_is_grey_for_a_moment_is_waited_for(mac):
    item = El("AXMenuItem", Title="New Folder with Selection", acts=["AXPress"])
    item.a["AXEnabled"] = False
    macax, _ = mac(El("AXWindow", Title="Files"), MenuBar=El("AXMenuBar", El("AXMenuBarItem", El("AXMenu", item), Title="File")))
    tries = []

    class Soon(dict):
        def get(self, k, d=None):
            if k == "AXEnabled":
                tries.append(k)
                return len(tries) > 3
            return dict.get(self, k, d)

        __getitem__ = get

    item.a = Soon(item.a)
    macax._press_menu("Desk", ["File", "New Folder with Selection"], True)
    assert item.log == ["AXPress"] and len(tries) > 3
    item.a = {**item.a, "AXEnabled": False}
    with pytest.raises(macax.AXFail, match="greyed out"):
        macax._press_menu("Desk", ["File", "New Folder with Selection"], True)


def test_keys_count_as_arriving_only_when_the_keyboard_is_with_the_app(monkeypatch):
    from argus import macax

    monkeypatch.setattr(macax, "front_pid", lambda: 200)
    for keyboard, has, sure in ((200, True, True), (300, False, False), (None, True, False)):
        monkeypatch.setattr(macax, "keyboard_pid", lambda k=keyboard: k)
        assert (macax.has_keys(Running()), macax.has_keys(Running(), sure=True)) == (has, sure)


def test_an_app_macos_quit_by_itself_is_found_again(monkeypatch):
    import AppKit
    import Quartz

    from argus import macax

    class Space:
        @staticmethod
        def sharedWorkspace():
            return Space

        @staticmethod
        def runningApplications():
            return [Running(-1, "Numbers", "com.apple.Numbers"), Running(300, "Desk")]

    class Apps:
        @staticmethod
        def runningApplicationWithProcessIdentifier_(pid):
            return Running(-1, "Numbers", "com.apple.Numbers")  # AppKit goes on saying that it has no process

    monkeypatch.setattr(AppKit, "NSWorkspace", Space)
    monkeypatch.setattr(AppKit, "NSRunningApplication", Apps)
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *a: [{"kCGWindowOwnerPID": 412, "kCGWindowLayer": 0}])
    found = macax.running("Numbers")
    assert found.processIdentifier() == 412 and found.localizedName() == "Numbers"


def test_command_and_shift_are_pressed_like_keys_and_let_go_after_it(monkeypatch):
    """An app that reads the keyboard itself, like Blender, waits for the Command key to go down: a letter that is only marked
    "with Command" was a plain letter there, so cmd+a selected nothing and new code went after the old."""
    import Quartz as Q

    cmd, shift, sent = Q.kCGEventFlagMaskCommand, Q.kCGEventFlagMaskShift, []
    held = cmd | shift | Q.kCGEventFlagMaskAlternate | Q.kCGEventFlagMaskControl
    monkeypatch.setattr(Q, "CGEventPost", lambda where, ev: sent.append((
        {Q.kCGEventKeyDown: "down", Q.kCGEventKeyUp: "up", Q.kCGEventFlagsChanged: "held"}[Q.CGEventGetType(ev)],
        Q.CGEventGetIntegerValueField(ev, Q.kCGKeyboardEventKeycode), Q.CGEventGetFlags(ev) & held)))
    mac = screenctl.MacPlatform()
    monkeypatch.setattr(screenctl.MacPlatform, "_keys_arrive", staticmethod(lambda: True))
    monkeypatch.setattr(screenctl, "_layout", lambda: {})
    mac.key("cmd+shift+n")
    assert sent == [("held", 55, cmd), ("held", 56, cmd | shift), ("down", 45, cmd | shift), ("up", 45, cmd | shift), ("held", 56, cmd), ("held", 55, 0)]
    sent.clear()
    mac.type_text(")")
    assert sent and not [f for what, _, f in sent if what == "up" and f]  # or the return after it would be a shift+return
    sent.clear()
    monkeypatch.setattr(mac, "_post", lambda ev: (_ for _ in ()).throw(OSError("gone")) if Q.CGEventGetType(ev) == Q.kCGEventKeyDown else Q.CGEventPost(0, ev))
    with pytest.raises(OSError):
        mac.key("cmd+n")
    assert sent[-1] == ("held", 55, 0)  # whatever happens, Command doesn't stay down


GERMAN = {**{c: (k, False) for c, k in {"z": 16, "y": 6, "-": 44, "+": 30, "#": 42, "6": 22, "7": 26, "4": 21, "0": 29, "s": 1}.items()},
          **{c: (k, True) for c, k in {"Z": 16, "/": 26, "?": 27, "=": 29, "&": 22, "*": 30, "$": 21, "_": 44}.items()}}


@pytest.fixture
def pressed(monkeypatch):
    """Every key that goes down, except the modifiers themselves: its number, the character it stands for and the modifiers held."""
    import Quartz as Q

    monkeypatch.setattr(screenctl.MacPlatform, "_keys_arrive", staticmethod(lambda: True))
    held = {"cmd": Q.kCGEventFlagMaskCommand, "shift": Q.kCGEventFlagMaskShift, "alt": Q.kCGEventFlagMaskAlternate, "ctrl": Q.kCGEventFlagMaskControl}

    def press(what, layout=None):
        sent, plat = [], screenctl.MacPlatform()
        monkeypatch.setattr(screenctl, "_layout", lambda: layout or {})
        monkeypatch.setattr(plat, "_post", lambda ev: Q.CGEventGetType(ev) == Q.kCGEventKeyDown and sent.append((
            Q.CGEventGetIntegerValueField(ev, Q.kCGKeyboardEventKeycode), Q.CGEventKeyboardGetUnicodeString(ev, 4, None, None)[1],
            "+".join(m for m, f in held.items() if Q.CGEventGetFlags(ev) & f))))
        plat.key(what[4:]) if what.startswith("key ") else plat.type_text(what)
        return sent

    return press


@pytest.mark.parametrize("keys, code, mods, on_us", [
    ("cmd+z", 16, "cmd", (6, "cmd")),  # pressed as on a US keyboard, this was cmd+y: redo
    ("cmd+shift+z", 16, "cmd+shift", (6, "cmd+shift")), ("cmd+-", 44, "cmd", (27, "cmd")), ("cmd+/", 26, "cmd+shift", (44, "cmd")),
    ("cmd+shift+/", 27, "cmd+shift", (44, "cmd+shift")), ("cmd+=", 30, "cmd", (24, "cmd")), ("cmd++", 30, "cmd", (24, "cmd")),
    ("cmd+plus", 30, "cmd", (24, "cmd")), ("cmd+shift+4", 21, "cmd+shift", (21, "cmd+shift")), ("cmd+s", 1, "cmd", (1, "cmd")),
    ("return", 36, "", (36, "")), ("cmd+[", 33, "cmd", (33, "cmd"))])
def test_shortcuts_are_pressed_on_the_users_own_keyboard(pressed, keys, code, mods, on_us):
    assert [(c, m) for c, _, m in pressed("key " + keys, GERMAN)] == [(code, mods)]
    assert [(c, m) for c, _, m in pressed("key " + keys)] == [on_us]


def test_a_shifted_key_types_what_it_does_on_a_us_keyboard(pressed):
    """key shift+6 is meant as ^: on a German keyboard it put an & into a formula."""
    assert pressed("key shift+6", GERMAN) == [(22, "^", "shift")] == pressed("key shift+6")
    assert pressed("key shift+/", GERMAN) == [(27, "?", "shift")] and pressed("key shift+z", GERMAN) == [(16, "Z", "shift")]
    assert pressed("key =", GERMAN) == [(29, "=", "shift")] and pressed("key z", GERMAN) == [(16, "z", "")]
    assert pressed("z=6*[^Z", GERMAN) == [(16, "z", ""), (29, "=", "shift"), (22, "6", ""), (30, "*", "shift"), (33, "[", ""), (22, "^", "shift"), (16, "Z", "shift")]


ASK = screenctl._layout  # before conftest puts a US keyboard in its place


def test_the_layout_is_asked_once_and_again_after_a_change(monkeypatch):
    import Foundation

    now, asked = {"id": "com.apple.keylayout.ABC-QWERTZ"}, []
    monkeypatch.setattr(Foundation, "CFPreferencesAppSynchronize", lambda app: True)
    monkeypatch.setattr(Foundation, "CFPreferencesCopyAppValue", lambda key, app: now["id"])
    monkeypatch.setattr(screenctl, "_ask_layout", lambda: asked.append(now["id"]) or GERMAN)
    monkeypatch.setattr(screenctl, "_LAYOUT", {"id": "", "keys": {}, "at": 0.0})
    assert ASK() is GERMAN and ASK() is GERMAN and len(asked) == 1
    now["id"] = "com.apple.keylayout.US"
    screenctl._LAYOUT["at"] = 0.0
    assert ASK() == {} and len(asked) == 1


def test_a_layout_that_cannot_be_told_leaves_a_us_keyboard(monkeypatch):
    rows = [["a", "A"], ["", ""], ["ß", "?"], [" ", " "], ["1", "A"]]
    out = {"stdout": screenctl.json.dumps(rows)}
    monkeypatch.setattr(screenctl.subprocess, "run", lambda *a, **k: SimpleNamespace(**out))
    assert screenctl._ask_layout() == {"a": (0, False), "ß": (2, False), " ": (3, False), "1": (4, False), "A": (0, True), "?": (2, True)}
    out["stdout"] = ""
    assert screenctl._ask_layout() == {}


def test_a_pulse_says_where_the_cursor_is(mac):
    field = El("AXTextField", Title="Save As", Value="Untitled")
    macax, app = mac(El("AXWindow", El("AXSheet", field), Title="note"), FocusedUIElement=field)
    now = macax.pulse("Desk")
    assert now[:4] == [1, "note", 1, "AXTextField"] and macax.ready_to_type(now) and desktopctl.ready_to_type(now)
    app.a["AXFocusedUIElement"] = El("AXButton", Title="Save")
    assert not macax.ready_to_type(macax.pulse("Desk"))


def test_the_benchmark_only_answers_messages_about_its_own_files(mac, monkeypatch):
    from argus import benchapps

    ok, other = El("AXButton", Title="OK", acts=["AXPress"]), El("AXButton", Title="OK", acts=["AXPress"])
    mine = El("AXWindow", text("“price-guide.pdf” couldn’t be opened."), ok, Subrole="AXDialog")
    yours = El("AXWindow", text("“taxes.pdf” couldn’t be opened."), other, Subrole="AXDialog")
    _, app = mac(yours, mine)
    ok.does = lambda act: app.a.update(AXWindows=[yours])
    monkeypatch.setattr(benchapps, "time", Clock())
    benchapps._dismiss("Desk", {"price-guide.pdf"})
    assert ok.log == ["AXPress"] and other.log == []


def test_closing_the_benchmarks_windows_throws_changes_away_only_there(mac, monkeypatch):
    from argus import benchapps

    dont = El("AXButton", Title="Delete", acts=["AXPress"])
    red, blue = El("AXButton", acts=["AXPress"]), El("AXButton", acts=["AXPress"])
    mine = El("AXWindow", red, Title="tea-orders", CloseButton=red)
    yours = El("AXWindow", blue, Title="Rent 2026", CloseButton=blue)
    _, app = mac(yours, mine)
    red.does = lambda act: mine.put(red, El("AXSheet", El("AXSplitGroup", text("Do you want to keep this new document “tea-orders”?"),
                                                          El("AXButton", Title="Save…"), dont)))
    dont.does = lambda act: app.a.update(AXWindows=[yours])
    monkeypatch.setattr(benchapps, "time", Clock())
    assert benchapps.close_windows("Desk", lambda title, path: title == "tea-orders") == 0
    assert dont.log == ["AXPress"] and blue.log == []


def tabbed(*names, shown):
    """One window with these documents as tabs. Returns (window, its close button, {name: the tab's own close button})."""
    close = {n: El("AXButton", Title="Close tab", acts=["AXPress"]) for n in names}
    bar = El("AXTabGroup", *[El("AXRadioButton", close[n], Subrole="AXTabButton", Title=n, Value=n == shown) for n in names])
    red = El("AXButton", acts=["AXPress"])
    return El("AXWindow", red, El("AXGroup", bar), Title=shown, CloseButton=red), red, close


def test_a_tab_of_yours_in_the_same_window_stays_open_and_unchanged(mac, monkeypatch):
    """macOS had opened a letter again as a tab next to the test's file: closing the window would have closed both."""
    from argus import benchapps

    win, red, close = tabbed("Letter to the bank", "team-notice", shown="team-notice")
    macax, app = mac(win)
    delete = El("AXButton", Title="Delete", acts=["AXPress"])
    question = El("AXSheet", El("AXSplitGroup", text("Do you want to keep this new document “team-notice”?"), delete, El("AXButton", Title="Cancel")))
    close["team-notice"].does = lambda act: win.put(*win.a["AXChildren"], question)
    delete.does = lambda act: win.put(red).a.update(AXTitle="Letter to the bank")  # the letter is what's left of the window
    monkeypatch.setattr(benchapps, "time", Clock())
    assert [(n, on) for n, on, _, _ in benchapps._tabs(win)] == [("Letter to the bank", False), ("team-notice", True)]
    assert benchapps.close_windows("Desk", lambda title, path: title == "team-notice") == 0
    assert red.log == [] and close["Letter to the bank"].log == [] and close["team-notice"].log == ["AXPress"] and delete.log == ["AXPress"]


def test_a_question_about_another_document_is_left_for_you(mac, monkeypatch):
    from argus import benchapps

    red, dont = El("AXButton", acts=["AXPress"]), El("AXButton", Title="Don’t Save", acts=["AXPress"])
    win = El("AXWindow", red, Title="tea-orders", CloseButton=red)
    mac(win)
    red.does = lambda act: win.put(red, El("AXSheet", text("Do you want to save the changes to “Letter to the bank”?"), dont))
    monkeypatch.setattr(benchapps, "time", Clock())
    assert benchapps.close_windows("Desk", lambda title, path: title == "tea-orders") == 1
    assert dont.log == [] and red.log == ["AXPress"]  # asked once, and then left alone


# ----------------------------------------------------------------------------- the dialog that saves, exports and opens files

class Dialog:
    """macOS' own Save or Open dialog on a window, with the shortcut that asks for a folder. Plays the keyboard, too."""

    def __init__(self, mac, kind="save-panel", answers=True):
        self.sent, self.went, self.answers = [], "", answers
        self.name = El("AXTextField", Identifier="saveAsNameTextField", Value="Untitled", Focused=True, can=["Value"])
        self.ok = El("AXButton", Title="Save" if kind == "save-panel" else "Open", Identifier="OKButton", acts=["AXPress"])
        places = El("AXScrollArea", El("AXOutline", *[El("AXRow", El("AXCell", text(p))) for p in ("iCloud Drive", "Desktop")], Identifier="_NS:8",
                                       Description="sidebar"))
        inside = El("AXSplitGroup", places, El("AXPopUpButton", Identifier="where popup", Description="Where:", Value="Desktop"),
                    *([self.name] if kind == "save-panel" else []), El("AXButton", Title="Cancel", Identifier="CancelButton"), self.ok)
        if kind == "save-panel":
            self.box = El("AXSheet", inside, Identifier=kind, Description="save")
            window = El("AXWindow", El("AXScrollArea", El("AXTextArea", Value="Dear all")), El("AXButton", Title="Bold"), self.box, Title="Letter")
        else:
            self.box = window = El("AXWindow", inside, Identifier=kind, Title="Open")
        self.inside = inside
        self.macax, self.app = mac(window)
        self.app.a["AXFocusedUIElement"] = self.name if kind == "save-panel" else self.ok

    def key(self, combo):
        self.sent.append(combo)
        if combo == "cmd+shift+g" and self.answers:
            self.path = El("AXTextField", Identifier="PathTextField", Value="", can=["Value"])
            self.box.put(self.inside, El("AXSheet", El("AXGroup", self.path)))
        elif combo == "return":
            self.went = self.path.a["AXValue"]
            self.box.put(self.inside)

    def type_text(self, text):
        self.sent.append(text)

    def secure_input(self):
        return False


@pytest.fixture
def dialog(mac, monkeypatch):
    from argus import macax

    def make(kind="save-panel", **k):
        d = Dialog(mac, kind, **k)
        monkeypatch.setattr(screenctl, "platform", lambda: d)
        monkeypatch.setattr(macax, "time", Clock())
        return d

    return make


def test_a_full_path_in_a_save_dialog_goes_to_the_folder_and_fills_in_the_name(dialog, tmp_path):
    d = dialog()
    said = d.macax.type_text("Desk", f"{tmp_path}/plan.pdf")
    assert said == f"Went to {tmp_path} and filled in the name \"plan.pdf\""
    assert d.sent == ["cmd+shift+g", "return"] and d.went == f"{tmp_path}/" and d.name.a["AXValue"] == "plan.pdf"
    assert d.ok.log == []  # saving itself is a step of its own, with its own questions
    d.sent.clear()
    assert d.macax.type_text("Desk", str(tmp_path) + "\n") == f"Went to {tmp_path}" and d.name.a["AXValue"] == "plan.pdf"


def after(d, seconds, what):
    """Have something happen in the app this long after now."""
    clock, sleep, due = d.macax.time, d.macax.time.sleep, d.macax.time.now + seconds

    def wait(s):
        sleep(s)
        if clock.now >= due and wait.what:
            wait.what, now = None, wait.what
            now()

    wait.what, clock.sleep = what, wait


def close(d):
    win = d.app.a["AXFocusedWindow"]
    win.put(*[c for c in win.a["AXChildren"] if c is not d.box])
    d.app.a["AXFocusedUIElement"] = win.a["AXChildren"][0]


def press_save(d):
    items = d.macax.read("Desk")["items"]
    return d.macax.click("Desk", next(i for i in items if i.get("name") == "Save")["id"])


def test_saved_is_said_when_the_file_is_there_not_when_the_button_was_pressed(dialog, tmp_path):
    d = dialog()
    d.macax.type_text("Desk", f"{tmp_path}/plan.pdf")
    d.ok.does = lambda act: (close(d), after(d, 2.5, lambda: (tmp_path / "plan.pdf").write_text("x")))
    began = d.macax.time.now
    assert press_save(d) == "Saved plan.pdf" and 2.4 < d.macax.time.now - began < 3.2


def test_a_save_that_asks_something_or_never_happens_is_not_called_saved(dialog, tmp_path):
    (tmp_path / "plan.pdf").write_text("old")
    d = dialog()
    d.macax.type_text("Desk", f"{tmp_path}/plan.pdf")
    replace = El("AXButton", Title="Replace", acts=["AXPress"])
    question = El("AXSheet", text("“plan.pdf” already exists. Do you want to replace it?"), replace, El("AXButton", Title="Cancel", acts=["AXPress"]))
    d.ok.does = lambda act: d.box.put(d.inside, question)
    with pytest.raises(d.macax.AXFail, match="plan.pdf isn't saved yet, Desk asks first: ““plan.pdf” already exists"):
        press_save(d)
    replace.does = lambda act: (close(d), (tmp_path / "plan.pdf").write_text("the new one"))
    items = d.macax.read("Desk")["items"]
    assert d.macax.click("Desk", next(i for i in items if i.get("name") == "Replace")["id"]) == "Saved plan.pdf"
    d = dialog()
    d.macax.type_text("Desk", f"{tmp_path}/other.pdf")
    with pytest.raises(d.macax.AXFail, match="dialog is still open: nothing is saved yet"):
        press_save(d)
    d.ok.does = lambda act: close(d)
    with pytest.raises(d.macax.AXFail, match="other.pdf isn't there yet"):
        press_save(d)


def pointer(d, monkeypatch):
    """Notes real clicks instead of making them."""
    clicks = []
    monkeypatch.setattr(screenctl, "platform", lambda: SimpleNamespace(move=lambda x, y: None, button=lambda x, y, down, *a: down and clicks.append((x, y))))
    monkeypatch.setattr(d.macax, "front", lambda *a, **k: contextlib.nullcontext(True))
    return clicks


def test_a_press_that_worked_is_not_done_twice_because_macos_reports_an_error(dialog, tmp_path, monkeypatch):
    """Pressing Save on a name that exists gives error -25205 and the question; Argus then clicked Save again."""
    (tmp_path / "plan.pdf").write_text("old")
    d = dialog()
    d.macax.type_text("Desk", f"{tmp_path}/plan.pdf")
    clicks = pointer(d, monkeypatch)
    question = El("AXSheet", text("“plan.pdf” already exists. Do you want to replace it?"), El("AXButton", Title="Replace"))
    d.ok.code, d.ok.does = -25205, lambda act: (d.box.put(d.inside, question), d.app.a.update(AXFocusedUIElement=question.a["AXChildren"][1]))
    with pytest.raises(d.macax.AXFail, match="asks first: ““plan.pdf” already exists"):
        press_save(d)
    assert d.ok.log == ["AXPress"] and clicks == []


def test_a_press_that_did_nothing_is_a_click_instead(dialog, monkeypatch):
    d = dialog()
    clicks = pointer(d, monkeypatch)
    button = El("AXButton", Title="Go", acts=["AXPress"], Position=(100, 200), Size=(40, 20))
    button.code = -25205
    d.app.a["AXFocusedWindow"].put(button)
    d.app.a["AXFocusedUIElement"] = button
    items = d.macax.read("Desk")["items"]
    assert d.macax.click("Desk", next(i for i in items if i.get("name") == "Go")["id"]) == "clicked" and len(clicks) == 1


def test_a_sheet_that_only_shows_progress_is_waited_for(dialog, tmp_path):
    d = dialog()
    d.macax.type_text("Desk", f"{tmp_path}/film.mov")
    win = d.app.a["AXFocusedWindow"]
    d.ok.does = lambda act: (close(d), win.put(win.a["AXChildren"][0], El("AXSheet", text("Creating film.mov…"), El("AXProgressIndicator"))),
                             after(d, 1.5, lambda: ((tmp_path / "film.mov").write_text("x"), win.put(win.a["AXChildren"][0]))))
    assert press_save(d) == "Saved film.mov"


def test_a_save_where_the_app_chose_the_folder_is_only_a_press(dialog):
    d = dialog()
    d.name.a["AXValue"] = "plan.pdf"
    d.ok.does = lambda act: close(d)
    assert press_save(d) == "pressed"
    d = dialog("open-panel")
    assert d.macax.confirming("Desk", d.ok) is None and d.macax.confirming("Desk", El("AXButton", Title="Save", Identifier="OKButton")) is None


def test_return_in_a_save_dialog_is_checked_like_its_button(dialog, tmp_path):
    d = dialog()
    assert d.macax.confirming("Desk", d.name) is not None
    d.box.put(d.inside, El("AXSheet", El("AXTextField", Identifier="PathTextField")))
    assert d.macax.confirming("Desk", d.name) is None  # return belongs to the field for a folder now


def test_a_place_that_does_not_exist_is_said_before_anything_is_pressed(dialog, tmp_path):
    d = dialog()
    with pytest.raises(d.macax.AXFail, match="there's no folder .*nowhere"):
        d.macax.type_text("Desk", f"{tmp_path}/nowhere/plan.pdf")
    assert d.sent == []
    d = dialog("open-panel")
    with pytest.raises(d.macax.AXFail, match="there's no file .*plan.pdf"):
        d.macax.type_text("Desk", f"{tmp_path}/plan.pdf")
    assert d.sent == []


def test_a_full_path_in_an_open_dialog_chooses_the_file(dialog, tmp_path):
    (tmp_path / "plan.pdf").write_text("x")
    d = dialog("open-panel")
    assert d.macax.type_text("Desk", f"{tmp_path}/plan.pdf") == f"Chose {tmp_path}/plan.pdf"
    assert d.went == f"{tmp_path}/plan.pdf" and d.ok.log == []


def test_a_dialog_whose_folder_field_never_opens_is_an_error_not_a_file_somewhere_else(dialog, tmp_path):
    d = dialog(answers=False)
    with pytest.raises(d.macax.AXFail, match="own field for a folder didn't open"):
        d.macax.type_text("Desk", f"{tmp_path}/plan.pdf")
    assert d.name.a["AXValue"] == "Untitled"


def test_a_path_is_only_words_without_such_a_dialog_and_a_name_is_only_a_name_in_one(dialog, mac, monkeypatch):
    d = dialog()
    monkeypatch.setattr(d, "type_text", lambda text: (d.sent.append(text), d.name.a.update(AXValue=text)))
    assert d.macax.type_text("Desk", "plan") == "typed" and d.sent == ["plan"]
    page = El("AXTextArea", Value="")
    macax, _ = mac(El("AXWindow", page, Title="Letter"), FocusedUIElement=page)
    keys = Keys()
    keys.type_text = lambda text: (keys.sent.append(text), page.a.update(AXValue=text))
    monkeypatch.setattr(screenctl, "platform", lambda: keys)
    assert macax.file_dialog("Desk") is None
    assert macax.type_text("Desk", "/tmp/plan.pdf") == "typed" and keys.sent == ["/tmp/plan.pdf"]


def test_a_dialog_is_read_before_the_window_behind_it_and_without_its_forty_places(dialog):
    d = dialog()
    items = d.macax.read("Desk")["items"]
    names = [i.get("name") or i.get("description") or i.get("value") for i in items]
    assert [i["role"] for i in items[:2]] == ["AXWindow", "AXSheet"] and items[1]["dialog"] == "save-panel"
    assert "Save" in names and "iCloud Drive" not in names and names.index("Save") < names.index("Bold")
    save = next(i for i in items if i.get("name") == "Save")
    d.ok.does = lambda act: close(d)
    d.macax.click("Desk", save["id"])
    assert d.ok.log == ["AXPress"]  # its number still leads to it, whatever order they are told in


def test_what_a_question_says_is_found_in_a_box_of_its_own(mac):
    macax, _ = mac(El("AXWindow", El("AXSheet", El("AXSplitGroup", text("Do you want to keep “plan”?"), El("AXGroup", text("You can go back later.")))), Title="plan"))
    assert macax.asks("Desk") == "Do you want to keep “plan”? You can go back later."


def test_a_grey_menu_item_says_which_question_is_open(mac, monkeypatch):
    item = El("AXMenuItem", Title="Print…", acts=["AXPress"])
    item.a["AXEnabled"] = False
    macax, _ = mac(El("AXWindow", El("AXSheet", text("Replace “plan.pdf”?")), Title="plan"),
                   MenuBar=El("AXMenuBar", El("AXMenuBarItem", El("AXMenu", item), Title="File")))
    monkeypatch.setattr(macax, "time", Clock())
    with pytest.raises(macax.AXFail, match="has to be answered first: Replace “plan.pdf”"):
        macax._press_menu("Desk", ["File", "Print…"], True)


def test_menus_of_an_app_that_just_came_forward_get_time_to_wake_up(mac, monkeypatch):
    clock, item = Clock(), El("AXMenuItem", Title="Print…", acts=["AXPress"])
    macax, _ = mac(El("AXWindow", Title="plan"), MenuBar=El("AXMenuBar", El("AXMenuBarItem", El("AXMenu", item), Title="File")))
    monkeypatch.setattr(macax, "time", clock)
    began = clock.now

    class Later(dict):
        def get(self, k, d=None):
            return clock.now - began > wakes if k == "AXEnabled" else dict.get(self, k, d)

        __getitem__ = get

    item.a, wakes = Later(item.a), 1.2
    monkeypatch.setitem(macax._BROUGHT, "at", began - 60)
    with pytest.raises(macax.AXFail, match="greyed out"):  # it has been in front for a minute: grey means grey
        macax._press_menu("Desk", ["File", "Print…"], True)
    began = clock.now
    monkeypatch.setitem(macax._BROUGHT, "at", began)
    macax._press_menu("Desk", ["File", "Print…"], True)
    assert item.log == ["AXPress"]


def test_programs_without_a_window_do_not_take_the_keyboard():
    """In a process of its own: the setting belongs to the whole program."""
    import subprocess

    code = ("from argus import runtime; runtime.stay_behind()\n"
            "from Foundation import NSBundle; from AppKit import NSApplication\n"
            "print(NSBundle.mainBundle().infoDictionary()['LSBackgroundOnly'], NSApplication.sharedApplication().activationPolicy())")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ["1", "2"], out.stderr[-400:]  # 2: a program that never comes to the front


# --------------------------------------------------------------------------- the window as you see it, and pictures of it

def _windows(monkeypatch, *shown, hidden=()):
    """A Mac screen of 1000 × 600 with these windows, front to back: (app, process id, x, y, width, height[, layer[, what is special
    about it]]), or a function that gives them. `hidden`: windows macOS doesn't list as being on the screen."""
    from argus import macax

    def listed(them, first=1):
        return [{"kCGWindowOwnerName": app, "kCGWindowOwnerPID": pid, "kCGWindowLayer": more[0] if more else 0, "kCGWindowAlpha": 1,
                 "kCGWindowNumber": n, "kCGWindowName": f"{app} window", "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h},
                 **(more[1] if more[1:] else {})} for n, (app, pid, x, y, w, h, *more) in enumerate(them, first)]

    mac = object.__new__(screenctl.MacPlatform)
    monkeypatch.setattr(screenctl.MacPlatform, "screen_size", lambda self: (1000.0, 600.0))
    monkeypatch.setattr(screenctl.MacPlatform, "_windows", lambda self, hidden_too=False, **kw: [
        *listed(shown[0]() if shown and callable(shown[0]) else shown), *(listed(hidden, 101) if hidden_too or kw.get("hidden") else [])])
    monkeypatch.setattr(macax, "running", lambda app: SimpleNamespace(
        processIdentifier=lambda: 200, bundleURL=lambda: SimpleNamespace(path=lambda: "/Applications/Notes.app")) if app == "Notes" else None)
    return mac


def test_the_frame_goes_around_the_window_with_its_dialogs_and_not_when_it_is_covered(monkeypatch):
    note = ("Notes", 200, 100, 50, 400, 300)
    assert _windows(monkeypatch, note).in_sight("Notes") == [100, 50, 400, 300]
    assert _windows(monkeypatch, ("Notes", 200, 150, 80, 200, 100), note).in_sight("Notes") == [100, 50, 400, 300]  # a dialog in front of it
    assert _windows(monkeypatch, ("Chrome", 7, 600, 50, 300, 300), note).in_sight("Notes") == [100, 50, 400, 300]  # next to it
    assert _windows(monkeypatch, ("Chrome", 7, 300, 50, 300, 300), note).in_sight("Notes") is None  # over a part of it
    assert _windows(monkeypatch, note, ("Chrome", 7, 0, 0, 1000, 600)).in_sight("Notes") == [100, 50, 400, 300]  # behind it
    assert _windows(monkeypatch, ("Chrome", 7, 0, 0, 1000, 600)).in_sight("Notes") is None  # no window, or on another Space


def test_what_covers_nothing_is_not_in_the_way_of_the_frame(monkeypatch):
    note = ("Notes", 200, 100, 50, 400, 300)
    for other in (("Dock", 5, 0, 0, 1000, 600), ("Window Server", 6, 0, 0, 1000, 600, 25), ("Clock", 8, 100, 50, 30, 20),
                  ("Open and Save Panel Service (SavePanel)", 9, 150, 80, 200, 200)):
        assert _windows(monkeypatch, other, note).in_sight("Notes") == [100, 50, 400, 300], other


def test_a_full_screen_window_in_pieces_is_one(monkeypatch):
    """Its toolbar and its page are windows of their own then."""
    assert _windows(monkeypatch, ("Notes", 200, 0, 0, 1000, 80), ("Notes", 200, 0, 80, 1000, 520)).in_sight("Notes") == [0, 0, 1000, 600]
    apart = _windows(monkeypatch, ("Notes", 200, 0, 0, 300, 200), ("Notes", 200, 600, 300, 300, 200))
    assert apart.in_sight("Notes") == [0, 0, 300, 200]  # two windows: the one in front


def test_a_full_screen_window_in_pieces_is_seen_and_worked_in_as_one(monkeypatch):
    """The strip with the toolbar is in front, but the page is what the picture and the clicks are about."""
    mac = _windows(monkeypatch, ("Notes", 200, 0, 0, 1000, 44), ("Notes", 200, 0, 0, 1000, 600), ("Chrome", 7, 0, 0, 1000, 600))
    assert mac.window_bounds("Notes") == (0, 0, 1000, 600) and mac.window_id("Notes") == 2
    mac = _windows(monkeypatch, ("Notes", 200, 0, 30, 1000, 50), ("Notes", 200, 0, 80, 1000, 520))  # one above the other
    assert mac.window_bounds("Notes") == (0, 30, 1000, 570) and mac.window_id("Notes") == 2
    assert mac.window_box(1) == mac.window_box(2) == (0, 30, 1000, 570) and mac.window_box(9) is None
    mac = _windows(monkeypatch, ("Notes", 200, 0, 30, 1000, 300), ("Notes", 200, 0, 330, 1000, 270))  # two windows, not a strip and its page
    assert mac.window_bounds("Notes") == (0, 30, 1000, 300)
    mac = _windows(monkeypatch, ("Chrome", 7, 0, 30, 1000, 50), ("Notes", 200, 0, 80, 1000, 520))  # somebody else's strip
    assert mac.window_bounds("Notes") == (0, 80, 1000, 520)


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(screenctl, "time", SimpleNamespace(time=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    return now


def test_a_picture_waits_until_the_window_has_arrived(monkeypatch, clock):
    small, full = ("Notes", 200, 10, 30, 400, 300), ("Notes", 200, 0, 30, 1000, 570)
    passing = ("Notes", 200, 0, 0, 1000, 600, 0, {"kCGWindowName": ""})  # what macOS shows while a window goes to full screen

    def then(*steps):
        clock[0], begun = 100.0, 100.0
        return _windows(monkeypatch, lambda: next(w for until, w in reversed(steps) if clock[0] - begun >= until))

    mac = then((0, [small]))
    assert mac.window_now("Notes", (10, 30, 400, 300)) == (10, 30, 400, 300) and clock[0] == 100.0  # where it was before: no waiting
    assert mac.window_now("Notes") == (10, 30, 400, 300) and clock[0] < 100.2
    assert then((0, [passing]), (0.5, [full])).window_now("Notes", (10, 30, 400, 300)) == (0, 30, 1000, 570)
    assert then((0, []), (0.4, [small])).window_now("Notes") == (10, 30, 400, 300)  # away for a moment
    grows = then(*((n / 20, [("Notes", 200, 10, 30, 400 + 60 * n, 300)]) for n in range(8)))
    assert grows.window_now("Notes") == (10, 30, 820, 300)  # it's still getting larger
    slides = then((0, [passing]))  # a presentation or a game: that is what the app shows
    assert slides.window_now("Notes") == (0, 0, 1000, 600) and 101.0 <= clock[0] < 101.2
    was = clock[0]
    assert slides.window_now("Notes", (0, 0, 1000, 600)) == (0, 0, 1000, 600) and clock[0] == was  # known from the picture before


def test_no_window_means_no_picture_never_the_whole_screen(monkeypatch, clock):
    mac = _windows(monkeypatch, ("Chrome", 7, 0, 0, 1000, 600))
    with pytest.raises(desktopctl.DesktopError, match="Notes has no window on the screen"):
        mac.window_now("Notes")
    assert clock[0] < 104


def test_what_belongs_into_a_picture_of_the_window(monkeypatch):
    """Its dialogs, menus and helpers do, and what macOS draws into its dialogs. What lies over it doesn't, and the rest doesn't matter."""
    def process(path, policy=0, bundle="test.app"):
        return SimpleNamespace(bundleURL=lambda: SimpleNamespace(path=lambda: path), bundleIdentifier=lambda: bundle, activationPolicy=lambda: policy)

    procs = {7: process("/Applications/Chrome.app"), 21: process("/Applications/Notes.app/Contents/Helpers/Paste.app", 1),
             22: process("/System/Library/Panel.xpc", 2, "com.apple.appkit.xpc.openAndSavePanelService"),
             23: process("/System/Library/Other.xpc", 2, "com.apple.other"), 24: process("/Applications/Notes.app-other/X.app")}
    monkeypatch.setattr(screenctl.MacPlatform, "_process", staticmethod(procs.get))
    note, area = ("Notes", 200, 100, 50, 400, 300), (100, 50, 400, 300)
    mac = _windows(
        monkeypatch,
        ("Notification Center", 30, 700, 20, 300, 80, 25),  # 1: elsewhere
        ("Reminder", 31, 450, 40, 300, 80, 25),  # 2: over a corner of it
        ("Argus", 32, 0, 0, 1000, 600, 25, {"kCGWindowSharingState": 0}),  # 3: what Argus draws on the screen is in no picture
        ("Dock", 5, 0, 0, 1000, 600, 20),  # 4: an invisible cover
        ("Ghost", 33, 0, 0, 1000, 600, 3, {"kCGWindowAlpha": 0}),  # 5: nothing to see
        ("Notes", 200, 120, 60, 80, 200, 101),  # 6: its open menu
        ("Paste", 21, 130, 60, 60, 60, 3),  # 7: its helper's panel
        ("Notes", 200, 200, 90, 200, 160),  # 8: its save dialog
        ("X", 24, 300, 100, 50, 50, 3),  # 9: another app with a name that only looks like it
        note,  # 10: the window
        ("Chrome", 7, 0, 0, 1000, 600),  # 11: behind it
        hidden=(("Save Panel", 22, 200, 90, 200, 160), ("Save Panel", 22, 0, 0, 90, 90), ("Other", 23, 1, 1, 90, 90), ("Chrome", 7, 200, 90, 200, 160)))
    own, over = mac._parts("Notes", area)
    assert own == [101, 6, 7, 8, 10] and over == [(450, 40, 300, 80), (300, 100, 50, 50)]


def test_a_picture_holds_only_the_apps_own_windows(monkeypatch):
    from PIL import Image

    asked = []
    whole, alone = Image.new("RGB", (800, 600), "red"), Image.new("RGB", (800, 600), "white")
    mac = _windows(monkeypatch, ("Reminder", 31, 450, 40, 300, 80, 25), ("Notes", 200, 100, 50, 400, 300))
    monkeypatch.setattr(screenctl.MacPlatform, "_process", staticmethod(lambda pid: None))
    monkeypatch.setattr(screenctl.MacPlatform, "_quick_grab", lambda self, x, y, w, h, only=None: asked.append(only) or (alone if only else whole))
    monkeypatch.setattr(screenctl.MacPlatform, "_slow_grab", lambda self, *a: asked.append("slow") or whole.copy())
    monkeypatch.setattr(screenctl.MacPlatform, "_quick", None)
    assert mac.picture("Notes", 100, 50, 400, 300) is alone and asked == [None, "slow", [2]]  # first: does the quick way work here
    asked.clear()
    assert mac.picture("Notes", 100, 50, 400, 300) is alone and asked == [[2]]
    asked.clear()
    monkeypatch.setattr(screenctl.MacPlatform, "_quick", False)  # only macOS' own tool: it takes the area as it is
    im = mac.picture("Notes", 100, 50, 400, 300)
    assert asked == ["slow"] and im.getpixel((750, 20)) == (128, 128, 128) and im.getpixel((100, 400)) == (255, 0, 0)


def test_a_picture_is_taken_again_when_the_window_moved_meanwhile(monkeypatch):
    from PIL import Image

    boxes, taken = [(10.0, 10.0, 400.0, 300.0)], []

    class Moving(screenctl.Platform):
        def window_now(self, app, last=None): return boxes[-1]
        def gone(self, app, box): return boxes[-1] != box
        def picture(self, app, x, y, w, h):
            taken.append(x)
            if moves[0]:
                moves[0] -= 1
                boxes.append((boxes[-1][0] + 5, 10.0, 400.0, 300.0))
            return Image.new("RGB", (800, 600), "white")
    monkeypatch.setattr(screenctl, "_need_screen", lambda app: None)
    monkeypatch.setattr(screenctl, "platform", lambda: here)
    here, moves = Moving(), [2]
    assert screenctl._take("Notes").x == 20 and taken == [10, 15, 20]
    moves[0] = 99
    with pytest.raises(desktopctl.DesktopError, match="keeps moving"):
        screenctl._take("Notes")


def test_the_quick_picture_is_used_only_when_it_shows_the_same(monkeypatch):
    from PIL import Image

    mac, made = object.__new__(screenctl.MacPlatform), []
    right, empty = Image.new("RGB", (40, 40), "white"), Image.new("RGB", (40, 40), "black")
    quick = [right]
    monkeypatch.setattr(screenctl.MacPlatform, "_quick_grab", lambda self, *a: made.append("quick") or quick[0])
    monkeypatch.setattr(screenctl.MacPlatform, "_slow_grab", lambda self, *a: made.append("slow") or right)
    monkeypatch.setattr(screenctl.MacPlatform, "_quick", None)
    for _ in range(3):
        assert mac.grab(0, 0, 20, 20) is right
    assert made == ["quick", "slow", "quick", "quick"] and screenctl.MacPlatform._quick is True  # compared once, then trusted
    made.clear()
    quick[0], screenctl.MacPlatform._quick = empty, None  # an empty desktop: macOS' own tool from then on
    for _ in range(3):
        assert mac.grab(0, 0, 20, 20) is right
    assert made == ["quick", "slow", "slow", "slow"] and screenctl.MacPlatform._quick is False
    made.clear()
    quick[0], screenctl.MacPlatform._quick = None, None  # not possible just now: nothing is settled by that
    mac.grab(0, 0, 20, 20)
    assert made == ["quick", "slow"] and screenctl.MacPlatform._quick is None


def test_two_pictures_of_the_same_window_a_blink_apart_are_alike():
    from PIL import Image, ImageDraw

    a = Image.new("RGB", (480, 480), "white")
    ImageDraw.Draw(a).rectangle((40, 40, 300, 200), fill="navy")
    b = a.copy()
    ImageDraw.Draw(b).rectangle((400, 400, 404, 430), fill="black")  # the cursor blinked
    assert screenctl._alike(a, b) and not screenctl._alike(a, Image.new("RGB", (480, 480), "navy"))


def test_windows_of_menu_bar_apps_count_but_not_the_systems_own(monkeypatch):
    import AppKit
    import Quartz

    from argus import macax

    def app(name, pid, path, policy=1):
        return SimpleNamespace(localizedName=lambda: name, processIdentifier=lambda: pid, activationPolicy=lambda: policy,
                               bundleURL=lambda: SimpleNamespace(path=lambda: path), bundleIdentifier=lambda: f"test.{name.lower()}")

    apps = [app("Memo", 1, "/Applications/Memo.app"), app("Tray", 2, "/Applications/Tray.app"), app("Quiet", 3, "/Applications/Quiet.app"),
            app("SecurityAgent", 4, "/System/Library/Frameworks/SecurityAgent.bundle"), app("Dockapp", 5, "/Applications/Dockapp.app", 0)]
    monkeypatch.setattr(AppKit, "NSWorkspace", SimpleNamespace(sharedWorkspace=lambda: SimpleNamespace(runningApplications=lambda: apps)))
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *a: [
        {"kCGWindowOwnerPID": pid, "kCGWindowLayer": layer, "kCGWindowBounds": {"Width": w, "Height": h}}
        for pid, layer, w, h in ((1, 0, 400, 300), (2, 25, 400, 300), (3, 0, 30, 20), (4, 0, 400, 300), (5, 0, 400, 300))])
    assert [a.localizedName() for a in macax.from_menu_bar()] == ["Memo"]


@pytest.fixture
def frames(monkeypatch):
    """Windows whose size can be set. The screen has room for 1000 × 560 below its menu bar."""
    from argus import macax

    wins, front = {}, []

    def window(name, x, y, w, h, **more):
        wins[name] = {"AXSubrole": "AXStandardWindow", "AXPosition": (x, y), "AXSize": (w, h), "settable": True, "most": (9999, 9999), **more}
        front.append(name)
        return wins[name]

    def put(el, attr, value):
        step = wins[el].get("step", 9999)  # how much it grows at a time
        wins[el][attr] = tuple(min(a, b, old + step) for a, b, old in zip(value, wins[el]["most"], wins[el]["AXSize"])) if attr == "AXSize" else value

    monkeypatch.setattr(macax, "windows", lambda app, retry=True: front)
    monkeypatch.setattr(macax, "_get", lambda el, attr: wins[el].get(attr))
    monkeypatch.setattr(macax, "_settable", lambda el, attr: wins[el]["settable"])
    monkeypatch.setattr(macax, "_room", lambda x, y: (0.0, 40.0, 1000.0, 560.0))
    monkeypatch.setattr(macax.AS, "AXValueCreate", lambda kind, value: value)
    monkeypatch.setattr(macax.AS, "AXUIElementSetAttributeValue", put)
    monkeypatch.setattr(macax.time, "sleep", lambda s: None)
    return window


def test_a_window_gets_all_the_room_there_is(frames):
    from argus import macax

    w = frames("page", 300, 200, 600, 270)
    assert macax.cramped("Canvas") and macax.enlarge("Canvas") == "made the window larger"
    assert (w["AXPosition"], w["AXSize"]) == ((0.0, 40.0), (1000.0, 560.0)) and not macax.cramped("Canvas")
    with pytest.raises(macax.AXFail, match="can't be made larger"):
        macax.enlarge("Canvas")


def test_a_window_that_grows_bit_by_bit_is_asked_until_it_stays(frames):
    """As Inkscape does on a Mac: asked once, it kept its height and Argus worked in a strip of a window."""
    from argus import macax

    w = frames("page", 0, 312, 944, 120, step=130)
    assert macax.enlarge("Canvas") == "made the window larger" and w["AXSize"] == (1000.0, 560.0)


@pytest.mark.parametrize("window", [
    {"x": 0, "y": 40, "w": 800, "h": 430}, {"x": 9, "y": 90, "w": 300, "h": 200, "settable": False}, {"x": 0, "y": 0, "w": 500, "h": 300, "AXFullScreen": True},
    {"x": 9, "y": 90, "w": 300, "h": 200, "AXSubrole": "AXDialog"}])
def test_windows_that_stay_the_size_they_are(frames, window):
    """Large enough, of one size, in full screen (or half of it), a dialog."""
    from argus import macax

    frames("one", **window)
    assert not macax.cramped("Canvas")


def test_the_screen_a_window_is_on_counts(monkeypatch):
    import AppKit

    from argus import macax

    def screen(x, y, w, h, bar=0, dock=0):
        box = lambda y, h: SimpleNamespace(origin=SimpleNamespace(x=x, y=y), size=SimpleNamespace(width=w, height=h))  # noqa: E731
        return SimpleNamespace(frame=lambda: box(y, h), visibleFrame=lambda: box(y + dock, h - dock - bar))

    screens = [screen(0, 0, 1000, 600, 30, 50), screen(1000, 200, 800, 400), screen(0, 600, 1200, 900, 30)]  # counted from the bottom, like macOS does
    monkeypatch.setattr(AppKit, "NSScreen", SimpleNamespace(screens=lambda: screens))
    assert macax._room(500, 300) == (0, 30, 1000, 520)
    assert macax._room(1500, 100) == (1000, 0, 800, 400)  # to the right of it
    assert macax._room(500, -300) == (0, -870, 1200, 870)  # above it
    assert macax._room(5000, 5000) == (0, 30, 1000, 520)  # on none: the first


# --------------------------------------------------------------------------- where a document is from

def _marked(path, name, value: bytes):
    import ctypes

    put = ctypes.CDLL(None, use_errno=True).setxattr
    put.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    if put(os.fsencode(path), name.encode(), value, len(value), 0, 0):
        pytest.skip("this disk keeps no marks on files")


def test_a_file_that_was_downloaded_or_sent_is_known_by_its_mark(tmp_path):
    from argus import macax

    def marked(value):
        f = tmp_path / f"{len(list(tmp_path.iterdir()))} ü.txt"
        f.write_text("x")
        if value:
            _marked(f, "com.apple.quarantine", value)
        return str(f)

    for value in (b"", b"0082;65a1;TextEdit;", b"0086;65a1;Numbers;", b"0002;65a1;Preview;"):  # apps in a sandbox mark what they save
        assert not macax.from_elsewhere(marked(value)), value
    for value in (b"0083;65a1;Safari;AB-C", b"0081;65a1;Chrome;AB-C", b"0181;65a1;Google\\x20Chrome;", b"0001;65a1;sharingd;", b"0001",
                  b"0082;65a1;WhatsApp;", b"0082;65a1;Microsoft\\x20Outlook;", b"zz;"):
        assert macax.from_elsewhere(marked(value)), value
    mine = marked(b"")
    _marked(mine, "com.apple.metadata:kMDItemWhereFroms", b"bplist00")
    assert macax.from_elsewhere(mine) and not macax.from_elsewhere(str(tmp_path / "gone.txt"))


def test_a_locked_screen_gets_no_keys_without_accessibility_either(monkeypatch):
    """macOS' script tool would type into the sign-in window."""
    ran = []
    monkeypatch.setattr(desktopctl, "_macax", lambda: None)
    monkeypatch.setattr(desktopctl, "_run", lambda cmd, **k: ran.append(cmd) or "{}")
    monkeypatch.setattr(desktopctl, "locked", lambda: True)
    mac = desktopctl.MacBackend()
    for op, more in (("type", {"text": "secret"}), ("key", {"keys": "return"})):
        with pytest.raises(desktopctl.DesktopError, match="locked"):
            mac.call(op, app="Memo", **more)
    assert ran == []
    monkeypatch.setattr(desktopctl, "locked", lambda: False)
    mac.call("type", app="Memo", text="hello")
    assert len(ran) == 1
