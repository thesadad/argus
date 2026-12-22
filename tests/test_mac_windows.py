"""Working in Mac windows through Accessibility (macax.py): selecting, sheets, saving, long lists, apps that say little.
A stand-in app answers instead of a real one: no windows, no keys."""
import os
import sys
import time

import pytest

from argus import desktopctl, screenctl

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility (pyobjc)")


class El:
    """A control as Accessibility tells about it: attributes without "AX", what can be done with it and what can be set."""

    def __init__(self, role, *kids, acts=(), can=(), does=None, sets=None, **attrs):
        self.a = {"AXRole": role, "AXEnabled": True, **{f"AX{k}": v for k, v in attrs.items()}}
        self.acts, self.can, self.does, self.sets, self.log = list(acts), {f"AX{c}" for c in can}, does, sets, []
        self.gone = False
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
        return 0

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


def test_shift_and_command_are_let_go_after_a_key(monkeypatch):
    import Quartz as Q

    sent = []
    monkeypatch.setattr(Q, "CGEventPost", lambda where, ev: sent.append((Q.CGEventGetType(ev) == Q.kCGEventKeyDown, Q.CGEventGetFlags(ev))))
    mac = screenctl.MacPlatform()
    monkeypatch.setattr(screenctl.MacPlatform, "_keys_arrive", staticmethod(lambda: True))
    mac.key("cmd+shift+n")
    both = Q.kCGEventFlagMaskCommand | Q.kCGEventFlagMaskShift
    assert [d for d, _ in sent] == [True, False] and sent[0][1] & both == both and not sent[1][1] & both
    sent.clear()
    mac.type_text(")")
    held = Q.kCGEventFlagMaskShift | Q.kCGEventFlagMaskCommand | Q.kCGEventFlagMaskAlternate | Q.kCGEventFlagMaskControl
    assert sent and not [f for down, f in sent if not down and f & held]  # or the return after it would be a shift+return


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
    red.does = lambda act: mine.put(red, El("AXSheet", El("AXButton", Title="Save…"), dont))
    dont.does = lambda act: app.a.update(AXWindows=[yours])
    monkeypatch.setattr(benchapps, "time", Clock())
    assert benchapps.close_windows("Desk", lambda title, path: title == "tea-orders") == 0
    assert dont.log == ["AXPress"] and blue.log == []
