"""How common apps behave: the things a person who knows the app does without thinking, and its menus don't say.

An app's menus and shortcuts are read from the app itself (pilot.menu_text), so what belongs here is only behaviour:
where text goes, what a key really does, the quickest way in. Short, because the model reads it with every request.
"""

from __future__ import annotations

NOTES = {
    "textedit": "The cursor starts at the beginning of an opened file: key cmd+down goes to the end. A new document has no "
                "file yet: key cmd+s opens a dialog where you type the name, then click \"Save\".",
    "notes": "key cmd+n makes a note and puts the cursor in it. The first line is the title; notes save themselves. "
             "key cmd+alt+f searches all notes.",
    "reminders": "key cmd+n adds a reminder to the open list with the cursor in it; key return adds the next one, key escape ends.",
    "calendar": "key cmd+n opens a quick field that understands \"Lunch with Sam tomorrow 12:30-13:30\"; key return adds it. "
                "key cmd+t is today, cmd+1 to cmd+4 are day, week, month, year.",
    "mail": "key cmd+n starts a message with the cursor in To; key tab moves on to Cc and Subject, then the text. Type an "
            "address and key tab to accept it. menu Message > Send sends (the user is asked).",
    "messages": "key cmd+n starts a chat: type the name, key return to accept it, key tab to the text field. key return there "
                "sends (the user is asked). A line break without sending is key alt+return.",
    "finder": "key cmd+shift+g opens a path field: type the path, key return. key cmd+shift+n makes a folder with its name "
              "ready to type; key return on a selected file renames it. key space previews, key cmd+down opens, key cmd+up goes "
              "up a folder. To put files into a new folder: select them all at once by name, menu File > New Folder with Selection, "
              "type the folder's name, key return.",
    "safari": "key cmd+l puts the cursor in the address field: type an address or a search, key return. key cmd+f finds on the "
              "page. key cmd+t is a new tab. After a page loads, look before you act on it.",
    "google chrome": "key cmd+l puts the cursor in the address field: type an address or a search, key return. key cmd+f finds on "
                     "the page. key cmd+t is a new tab. After a page loads, look before you act on it.",
    "preview": "menu Tools > Adjust Size… changes an image's size. key cmd+l and cmd+r turn it. menu File > Export… saves it in "
               "another format.",
    "keynote": "Double-click a text box to edit it (or click it once and type to replace all of it); key cmd+return ends editing. "
               "key cmd+shift+n adds a slide after the selected one. menu File > Export To > PDF… exports. key cmd+alt+p plays.",
    "pages": "Typing goes to the cursor. key cmd+down is the end of the document. menu File > Export To > PDF… exports.",
    "numbers": "Click a cell and type: that replaces what it holds. key tab goes right, key return goes down. A cell that starts "
               "with = is a formula. key cmd+return ends editing. A pivot table's fields are ticked in the sidebar; dates are grouped by "
               "month by themselves.",
    "music": "key cmd+f puts the cursor in search. key space plays and pauses, key cmd+right is the next song.",
    "spotify": "key cmd+k puts the cursor in search: type, key return. key space plays and pauses, key cmd+right is the next song.",
    "slack": "key cmd+k jumps to a person or channel: type the name, key return. key return in a message sends it (the user is "
             "asked); key shift+return is a new line.",
    "microsoft word": "key cmd+down is the end of the document. menu File > Save As… or Export saves elsewhere.",
    "microsoft excel": "Click a cell and type: that replaces what it holds. key tab goes right, key return goes down. A cell that starts "
                       "with = is a formula. "
                       "key ctrl+g goes to a cell by name.",
    "microsoft powerpoint": "key cmd+shift+n adds a slide. Click a text box, then type. key cmd+shift+return plays from the start.",
    "photos": "key return edits the selected photo, key escape ends. menu File > Export > Export Photos… saves copies.",
    "adobe photoshop": "It draws its own window: use see. Tools are single keys: v move, b brush, e eraser, t type, w quick "
                       "selection, m marquee, c crop. key cmd+j copies the layer, key cmd+t transforms it and key return applies. "
                       "menu File > Export > Export As… saves a copy.",
    "figma": "It draws its own window: use see. v moves, r is a rectangle, t is text, f is a frame. key cmd+/ opens quick actions: "
             "type the command, key return.",
    "calculator": "Type the sum with keys, then key return. The result is the text in the window: look to read it.",
    "maps": "key cmd+f puts the cursor in search: type the place, key return.",
    "freeform": "It draws its own board: use see.",
}
_SAME = {"arc": "google chrome", "brave browser": "google chrome", "microsoft edge": "google chrome", "chromium": "google chrome",
         "vivaldi": "google chrome", "opera": "google chrome", "firefox": "google chrome", "pixelmator pro": "adobe photoshop"}


def for_app(app: str) -> str:
    """What to know before working in this app ("" when there's nothing special)."""
    from . import desktopctl

    k = desktopctl._key(app or "")
    if k in NOTES:
        return NOTES[k]
    base = next((n for n in (*NOTES, *_SAME) if k.startswith(n + " ")), k)  # "Adobe Photoshop 2026"
    return NOTES.get(_SAME.get(base, base), "")
