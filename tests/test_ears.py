""""Hey Argus" (ears.py): when it listens, when it doesn't, where your request ends, and cutting in while it speaks. The sound here
is made up and so is speech-to-text; nothing uses the microphone or the loudspeaker."""
import re
import sys
import threading
import time

import pytest

np = pytest.importorskip("numpy")

from argus import ears, island, voice  # noqa: E402

RATE, BLOCK = ears.RATE, ears.BLOCK
Listener = ears.Listener
mac = pytest.mark.skipif(sys.platform != "darwin", reason="Argus speaks with the Mac's own voice")


class Room:
    """Everything said in here is a tone as loud as its number, so the pretend speech-to-text knows what was said."""

    def __init__(self, judge=(0.0, 0.0), aside=lambda fn: fn()):
        self.lines, self.events, self.now, self.read, self.sure = {}, [], {}, [], 1.0
        self.ear = Listener(tell=self.tell, state=lambda **new: self.now.update(new), vad=lambda block: float(block.any()),
                                 fits=self.fits, hear=self.hear, aside=aside, judge=lambda sound: judge)

    def tell(self, what, **more):
        self.events.append((round(self.ear.pos / RATE, 1), what, more))

    def words(self, sound) -> str:
        tones = [int(round(float(x) * 1000)) for x in sound]
        heard = [n for i, n in enumerate(tones) if n and (not i or tones[i - 1] != n)]
        return " ".join(self.lines[n] for n in heard)

    def fits(self, sound):
        return 0.9 if re.match(r"hey,? argus", self.words(sound), re.I) else 0.0

    def hear(self, sound, model="", prefix="", cfg=None, wanted=lambda: True):
        text = self.words(sound)
        self.read.append((model or "best", text))
        return {"text": text, "language": "en", "begins": self.sure, **({"skipped": True, "text": ""} if not wanted() else {}),
                **({"command": True} if re.fullmatch(r"(?:scroll|undo)\b.*", ears._wish(text, True), re.I) else {})}

    def play(self, *parts):
        """Seconds of silence, or what somebody says: at three words a second, or in so many seconds."""
        for part in parts:
            tone = 0
            if not isinstance(part, (int, float)):
                text, part = part if isinstance(part, tuple) else (part, max(0.5, len(part.split()) / 3))
                tone = len(self.lines) + 1
                self.lines[tone] = text
            for _ in range(int(part * RATE / BLOCK)):
                self.ear.feed(np.full(BLOCK, tone / 1000, "float32"))
        return self

    def heard(self, *kinds):
        return [(what, more.get("text", "")) for _, what, more in self.events if not kinds or what in kinds]


# --------------------------------------------------------------------------- when it's for Argus

def test_a_request_in_one_breath():
    r = Room().play(1, "Hey Argus, draw a small fox in Blender", 1.1)
    assert r.heard() == [("called", "")] and r.now["phase"] == "listening"  # you may only be thinking
    assert r.now["words"] == "draw a small fox in Blender"  # what you said shows while you speak
    r.play(0.3)
    at, what, more = r.events[-1]
    assert (what, more) == ("request", {"text": "Draw a small fox in Blender", "language": "en", "question": False})
    assert r.now["phase"] == "idle" and r.now["words"] == "Draw a small fox in Blender"
    r.play("and now the radio plays", 3)  # what comes next isn't for Argus
    assert len(r.events) == 2


def test_what_others_say_is_never_written_down():
    r = Room().play("I told August about the fox yesterday and he laughed", 1, "Please stop that", 1, ("Hm", 0.2), 5)
    assert r.events == [] and r.read == [] and not r.ear.yours()
    assert len(r.ear.sound) * BLOCK <= 12.1 * RATE  # and the sound itself is forgotten after a few seconds


def test_an_unfinished_sentence_gets_more_time():
    r = Room().play("Hey Argus, draw Leo Messi as a character in", 2.4, "Blender", 1.4)
    assert r.heard("request") == [("request", "Draw Leo Messi as a character in Blender")]
    r = Room().play("Hey Argus, draw Leo Messi as a character in", 3.2)
    assert r.heard("request") == [("request", "Draw Leo Messi as a character in")]  # but not for ever


def test_a_short_command_needs_no_time_to_think():
    r = Room().play("Hey Argus, scroll down", 0.8)
    assert r.heard("request") == [("request", "Scroll down")]


def test_only_hey_argus_means_its_your_turn():
    r = Room().play(("Hey Argus", 0.7), 0.8)
    assert r.heard() == [("called", ""), ("ready", "")] and r.ear.yours()
    r.play(1.5, "what is the weather in Dhaka", 1.4)
    assert r.heard("request") == [("request", "What is the weather in Dhaka")]
    quiet = Room().play(("Hey Argus", 0.7), 0.8, ears.WAIT)
    assert quiet.heard()[-1] == ("silence", "") and not quiet.ear.yours()


def test_saying_it_twice_is_not_the_request():
    r = Room().play(("Hey Argus", 0.7), 0.8, "Hey Argus, open my notes", 1.4)
    assert r.heard("request") == [("request", "Open my notes")]
    assert ears._wish("Hey Argus. Hey Argus, open Notes", True) == "open Notes"
    assert ears._wish("Hey August, open Notes", True) == ears._wish("Argus open Notes", True) == "open Notes"
    assert ears._wish("August is hot", False) == "August is hot"  # nobody called: that word was yours
    assert ears._wish("Hey Argentina, we won", True) == "Hey Argentina, we won"


def test_what_only_sounded_like_it_goes_nowhere():
    r = Room()
    r.sure = 0.01  # the better model rules it out
    r.play("Hey Argus is what it sounded like", 2)
    assert r.heard() == [("called", ""), ("nothing", "")] and not r.ear.yours()


def test_a_cough_is_not_an_answer():
    r = Room()
    r.ear.listen(5, question=True)
    r.play(("You're welcome.", 0.3), 1.5)  # what's written down when there was only a noise
    assert r.heard() == [] and r.ear.yours()  # still your turn
    r.play(5)
    assert r.events[-1][1:] == ("silence", {"question": True})


def test_what_goes_wrong_is_said():
    r = Room()

    def broken(*a, **k):
        raise RuntimeError("no memory left")
    r.play("Hey Argus, open my", 0.1)
    r.ear.hear = broken
    r.play(1)
    assert r.heard("problem") == [("problem", "RuntimeError: no memory left")] and not r.ear.yours()


def test_you_go_on_while_it_writes():
    later = []
    r = Room(aside=later.append).play("Hey Argus, draw a fox", 0.6)
    assert len(later) == 1  # it began to write down what you said
    r.play("with a red hat", 0.1)
    later.pop(0)()  # done, but you've gone on: that text is old
    assert r.heard("request") == []
    r.play(0.5)
    later.pop(0)()
    r.play(1)
    assert r.heard("request") == [("request", "Draw a fox with a red hat")]


# --------------------------------------------------------------------------- answers, and "stop"

@pytest.mark.parametrize("said, yes, rest", [("Yes, go ahead", True, ""), ("Sure", True, ""), ("No", False, ""), ("Don't", False, ""),
                                             ("No, make it blue instead", False, "make it blue instead"), ("Stop", False, "")])
def test_yes_or_no(said, yes, rest):
    r = Room()
    r.ear.listen(8, question=True)
    r.play(0.5, said, 1.6)
    assert r.events[-1][1:] == ("answer", {"yes": yes, "text": said, "rest": rest, "language": "en"})


def test_a_question_back_is_a_question():
    r = Room()
    r.ear.listen(8, question=True)
    r.play(0.5, "What does the code do?", 1.6)
    assert r.events[-1][1:] == ("request", {"text": "What does the code do?", "language": "en", "question": True})


def test_stop_is_enough_while_it_works():
    r = Room().play("Stop", 1)
    assert r.events == []
    r.ear.busy = True
    r.play("Stop", 0.6)
    assert r.heard() == [("stop", "")]
    r.play("they never stop talking about the weather here", 1)
    assert len(r.events) == 1
    r.play("Hey Argus, stop", 1)
    assert r.heard()[1:] == [("called", ""), ("stop", "")]


@pytest.mark.parametrize("speaking, heard, wanted", [
    (True, (0.0, 0.2), "stop"), (True, (0.05, 0.0), "called"), (True, (0.01, 0.1), ""),
    (False, (0.0, 0.5), "stop"), (False, (0.0, 0.2), ""), (False, (0.5, 0.0), "")])  # in silence the small model hears well enough
def test_the_better_model_listens_again(speaking, heard, wanted):
    """Over Argus' voice words come out rough: what the small model misses, the large one still catches."""
    r = Room(judge=heard)
    r.ear.busy = True
    if speaking:
        r.ear.says(np.zeros(8 * RATE, "float32"), 0)
    r.play(1.5, ("mumble", 0.7), 1)
    assert [what for what, _ in r.heard()][:1] == ([wanted] if wanted else [])


def test_you_can_cut_in_while_it_speaks():
    r = Room()
    r.ear.says(np.zeros(8 * RATE, "float32"), 0)
    r.play(1.5, "my best stop", 1)  # words come out less clearly then
    assert r.heard() == [("stop", "")]
    r = Room()
    r.ear.says(np.zeros(8 * RATE, "float32"), 0)
    r.play(1.5, "Hey Argus, make it red", 1.6)
    assert r.heard() == [("called", ""), ("request", "Make it red")]
    r = Room()
    r.ear.says(None, 0)  # no telling what it says: that's only its own voice
    r.play("Stop", 1)
    assert r.events == [] and r.read == []


def test_an_answer_by_click_ends_the_listening(monkeypatch):
    r = Room()
    r.ear.listen(20, question=True)
    monkeypatch.setitem(ears._ON, "ear", r.ear)
    monkeypatch.setattr(ears, "_SAY", {**ears._SAY, "now": None, "next": [{"text": "May I?", "question": True}, {"text": "Done.", "question": False}]})
    ears.settled()
    assert not r.ear.yours() and [x["text"] for x in ears._SAY["next"]] == ["Done."]
    r.ear.listen(20)  # it's your turn, but nobody asked anything
    ears.settled()
    assert r.ear.yours()
    ears.forget()
    assert not r.ear.yours()


# --------------------------------------------------------------------------- Argus' own voice

def speech(seconds, seed):
    """Something like speech: noise in the range of a voice, louder and quieter a few times a second."""
    g = np.random.default_rng(seed)
    n = int(seconds * RATE)
    x = np.fft.rfft(g.normal(size=n))
    hz = np.fft.rfftfreq(n, 1 / RATE)
    x *= np.exp(-((np.log2(np.maximum(hz, 1) / 700)) ** 2) / 2)
    loud = np.interp(np.arange(n), np.arange(0, n + 2000, 2000), g.uniform(0, 1, n // 2000 + 2)[:len(np.arange(0, n + 2000, 2000))])
    x = np.fft.irfft(x, n) * loud
    return (0.1 * x / np.sqrt((x ** 2).mean())).astype("float32")


def in_room(x, late, seed):
    """As a microphone hears it: later, and with the echo of the walls."""
    g = np.random.default_rng(seed)
    walls = g.normal(size=2400) * np.exp(-np.arange(2400) / 500) * 0.15
    walls[0] = 1
    return np.concatenate([np.zeros(late), np.convolve(x, walls)]).astype("float32")


def level(x):
    return float(np.sqrt((x ** 2).mean()))


def test_its_own_voice_is_taken_out_and_yours_stays():
    said = speech(6, 1)
    heard = 0.4 * in_room(said, 1700, 2)[:6 * RATE]
    you = np.zeros(6 * RATE, "float32")
    you[4 * RATE:5 * RATE] = speech(1, 3)
    noise = np.random.default_rng(4).normal(0, 0.0005, 6 * RATE).astype("float32")
    e = ears.Echo(said, 0)
    alone = e.clean((heard + noise)[:4 * RATE], 0)
    assert abs(e.late - 1700) < 100 and e.sure > ears.Echo.THERE  # it found out how late its voice arrives
    assert level(alone[RATE:]) < 0.1 * level(heard[RATE:4 * RATE])
    both = e.clean((heard + you + noise)[RATE:5 * RATE], RATE)[3 * RATE:]
    mine = you[4 * RATE:5 * RATE]
    assert np.corrcoef(both, mine)[0, 1] > 0.9 and level(both) > e.loud * ears.Echo.OVER  # loud enough to be somebody


def test_with_headphones_nothing_is_taken_out():
    you = speech(4, 5)
    e = ears.Echo(speech(6, 1), 0)
    assert np.array_equal(e.clean(you, 0), you) and e.sure < ears.Echo.THERE


def test_after_a_stop_there_is_nothing_more_to_take_out():
    e = ears.Echo(np.ones(6 * RATE, "float32"), 0)
    e.late = 800
    assert e.over() > 6 * RATE
    e.cut(2 * RATE)
    assert e.over() < 2.5 * RATE


# --------------------------------------------------------------------------- speaking

@pytest.fixture
def mouth(monkeypatch):
    """Speaks into a list instead of the room."""
    said = []
    monkeypatch.setattr(ears, "_SAY", {"next": [], "now": None, "thread": None, "proc": None, "turn": 0, "n": 0})
    monkeypatch.setitem(ears._ON, "ear", None)
    monkeypatch.setattr(ears, "_sound", lambda text: "")
    monkeypatch.setattr(ears, "_aloud", lambda text, turn, update=False: (said.append(text), time.sleep(0.05)))
    yield said
    end = time.time() + 3
    while ears._SAY["thread"] is not None and time.time() < end:
        time.sleep(0.01)


def spoken(said, n):
    end = time.time() + 3
    while (len(said) < n or ears._SAY["thread"] is not None or ears._SAY["now"]) and time.time() < end:
        time.sleep(0.01)
    return said


@mac
def test_news_is_only_worth_hearing_while_its_new(mouth):
    ears.say("I'm opening Blender.", update=True)
    time.sleep(0.02)
    for n in range(3):
        ears.say(f"Part {n}.", update=True)
    ears.say("Done: **one** [[slnc 900]] fox.")
    assert spoken(mouth, 2) == ["I'm opening Blender.", "Done: **one** slnc 900 fox."]  # and no commands to the voice in it


@mac
def test_with_the_screen_locked_it_keeps_the_answer_to_itself(mouth, monkeypatch):
    ear = Room().ear
    monkeypatch.setitem(ears._ON, "ear", ear)
    monkeypatch.setattr(ears, "_locked", lambda: True)
    ears.say("Your doctor's appointment is at three.")
    ears.say("Shall I move it?", listen=9, question=True)
    assert ears._SAY["thread"] is None and mouth == [] and not ear.yours()
    monkeypatch.setattr(ears, "_locked", lambda: False)
    ears.say("Done.")
    assert spoken(mouth, 1) == ["Done."]


@mac
def test_after_a_question_it_listens(mouth, monkeypatch):
    r = Room()
    monkeypatch.setitem(ears._ON, "ear", r.ear)
    ears.say("May I run this code?", listen=9, question=True)
    spoken(mouth, 1)
    assert r.ear.question and r.ear.yours() and not r.ear.speaking
    r.ear.forget()
    ears.say("May I run this code?", listen=9, question=True)
    time.sleep(0.02)
    ears.hush()  # you clicked meanwhile
    spoken(mouth, 2)
    assert not r.ear.yours()


def test_you_come_first(monkeypatch):
    r = Room()
    monkeypatch.setitem(ears._ON, "ear", r.ear)
    monkeypatch.setattr(ears, "_SAY", {**ears._SAY, "turn": 4})
    assert ears._my_turn(4, True) and not ears._my_turn(3, True)  # nobody speaks; that one was silenced
    r.ear.listen(5)
    assert not ears._my_turn(4, True)  # news is only shown while you talk to Argus
    threading.Timer(0.15, r.ear.forget).start()
    began = time.time()
    assert ears._my_turn(4, False) and time.time() - began > 0.1  # an answer waits until you're done


def test_long_answers_begin_at_once():
    assert ears._parts("One. Two.") == ["One. Two."]
    text = " ".join(["This is a sentence of some length, isn't it?"] * 12)
    long = ears._parts(text)
    assert len(long) > 2 and all(len(p) <= 200 for p in long) and " ".join(long) == text


def test_how_loud_it_is_moment_by_moment():
    step = RATE // 30
    got = ears._loud(np.concatenate([np.zeros(step), np.full(step * 9, 0.2)]).astype("float32"))
    assert len(got) == 10 and got[0] == 0 and got[-1] == 1.0 and ears._loud(np.zeros(5, "float32")) == []


def test_a_bangla_answer_gets_a_bangla_voice(monkeypatch):
    monkeypatch.setattr(ears, "natural", lambda: [])
    voices = "Daniel              en_GB    # Hello! My name is Daniel.\nPiya                bn_IN    # নমস্কার\n"
    monkeypatch.setattr(ears.subprocess, "run", lambda *a, **k: type("P", (), {"stdout": voices})())
    assert ears._voice_for("আপনার ছবি তৈরি।", "Daniel") == ["-v", "Piya"]
    assert ears._voice_for("Your picture is ready.", "Daniel") == ["-v", "Daniel"] and ears._voice_for("Ready.", "") == []
    assert ears._voice_for("Готово, всё сохранено.", "Daniel") == []  # no such voice here: the Mac's own choice


# --------------------------------------------------------------------------- on and off

@pytest.fixture
def pill(monkeypatch):
    shown = []
    monkeypatch.setattr(island, "S", {**island.S, "on": False, "problem": "", "phase": "idle", "asks": [], "work": None, "app": ""})
    monkeypatch.setattr(island, "_EVENTS", [])
    monkeypatch.setattr(island, "window", lambda what, *a: shown.append(what))
    return shown


def test_being_called_shows_the_pill_not_the_app(pill, monkeypatch):
    from argus import companion

    done = []
    for name in ("hush", "chime"):
        monkeypatch.setattr(ears, name, lambda name=name: done.append(name))
    monkeypatch.setattr(voice, "ready", lambda: done.append("model"))
    monkeypatch.setattr(companion, "_front_app", lambda: ("TextEdit", 1))
    ears._heard("called")
    assert pill == ["show"] and done == ["hush", "model"] and island.S["app"] == "TextEdit"  # nothing else is opened
    ears._heard("ready")
    ears._heard("request", text="Make it bold", language="en")
    assert done[-1] == "chime" and [e["what"] for e in island._EVENTS] == ["called", "ready", "request"]
    assert island._EVENTS[-1]["app"] == "TextEdit" and island._EVENTS[-1]["text"] == "Make it bold"
    ears._heard("stop")
    assert done[-1] == "hush"


def test_it_listens_only_when_you_said_so(isolated, pill, monkeypatch):
    began = threading.Event()
    monkeypatch.setattr(ears, "supported", lambda: "")
    monkeypatch.setattr(ears, "_listen", began.set)
    monkeypatch.setattr(ears, "_ON", {**ears._ON, "thread": None, "mic": None, "ear": None, "awake": None})
    assert voice.settings()["wake"] is None  # you haven't been asked
    ears.sync()
    assert ears._ON["thread"] is None and not began.is_set()
    voice.save_settings({"wake": True})  # takes effect at once
    assert began.wait(2)
    off = []
    ears._ON["mic"] = type("Mic", (), {"stop": lambda self: off.append("mic")})()
    voice.save_settings({"wake": False})
    assert off == ["mic"] and ears._ON["thread"] is None and ears._ON["mic"] is None and island.S["on"] is False


def test_where_it_cant_work_it_says_why(monkeypatch):
    from argus.webapp import server

    monkeypatch.setitem(server.STATE, "desktop", False)
    assert ("not in a browser" if sys.platform == "darwin" else "Mac app only") in ears.supported()


@pytest.fixture
def mic(pill, monkeypatch):
    """"Hey Argus" switched on, with a pretend microphone: what it hears is what the test hands over."""
    r = Room()
    r.mics, r.allowed, r.sleeps, r.locked = [], ["yes"], [], False

    class Mic:
        def __init__(self, take):
            self.take, self.runs, self.at = take, 0, time.time()
            r.mics.append(self)

        def start(self):
            self.runs += 1

        def stop(self):
            self.runs = 0

    def listener(tell):
        r.tell = lambda what, **more: tell(what, **more)
        r.ear.tell = r.tell
        return r.ear
    monkeypatch.setattr(ears, "Mic", Mic)
    monkeypatch.setattr(ears, "Listener", listener)
    monkeypatch.setattr(ears, "_awake", lambda: None)
    monkeypatch.setattr(ears, "_locked", lambda: r.locked)
    monkeypatch.setattr(ears, "allowed", lambda: r.allowed.pop(0) if len(r.allowed) > 1 else r.allowed[0])
    monkeypatch.setattr(ears, "fit", lambda sound, name="base": 0.0)
    monkeypatch.setattr(ears, "_heard", lambda what, **more: island.event(what, **more))
    monkeypatch.setattr(voice, "_engine", lambda name: {})
    monkeypatch.setattr(voice, "on_disk", lambda name: "here")
    monkeypatch.setattr(ears, "_ON", {**ears._ON, "thread": None, "mic": None, "ear": None, "busy": False})
    sleep = time.sleep
    monkeypatch.setattr(ears.time, "sleep", lambda s: (r.sleeps.append((s, island.S["problem"])), sleep(min(s, 0.01))))

    def until(what, secs=5):
        end = time.time() + secs
        while not what() and time.time() < end:
            sleep(0.01)
        return what()

    def start():
        r.thread = ears._ON["thread"] = threading.Thread(target=ears._listen, daemon=True)
        r.thread.start()
        assert until(lambda: island.S["on"] and r.mics and r.mics[0].runs == 1)

    def said(text, quiet=1.5):  # macOS hands over a tenth of a second at a time
        tone = len(r.lines) + 1
        r.lines[tone] = text
        tones = np.concatenate([np.full(int(1.7 * RATE), tone / 1000), np.zeros(int(quiet * RATE))]).astype("float32")
        for i in range(0, len(tones) - 1536, 1536):
            r.mics[0].take(tones[i:i + 1536])
    r.start, r.until, r.said = start, until, said
    yield r
    ears.stop()
    r.thread.join(5)


def test_the_microphone_from_start_to_end(mic):
    """Permission, start, a request through the microphone, off."""
    mic.allowed[:] = ["no", "yes"]
    mic.start()
    assert mic.sleeps[0] == (2, ears.NOT_ALLOWED)  # it said what's missing and waited for you
    mic.said("Hey Argus, open my notes")
    assert mic.until(lambda: any(e["what"] == "request" for e in island._EVENTS))
    assert island._EVENTS[-1]["text"] == "Open my notes"
    ears.stop()
    mic.thread.join(5)
    assert not mic.thread.is_alive() and mic.mics[0].runs == 0 and island.S["on"] is False and "base" not in voice.PINNED


def test_nobody_can_ask_it_anything_while_the_screen_is_locked(mic):
    mic.start()
    mic.said("Hey Argus, read me the", 0)
    assert mic.until(lambda: mic.now.get("phase") == "listening")
    mic.locked = True
    assert mic.until(lambda: island.S["locked"]) and mic.mics[0].runs == 0  # the microphone is off, not only ignored
    assert mic.now["phase"] == "idle" and island._EVENTS[-1]["what"] == "silence"  # the pill goes away
    mic.said("Hey Argus, what's in my last email")  # nothing comes from a microphone that is off; if it did, nobody would listen
    mic.locked = False
    assert mic.until(lambda: not island.S["locked"] and mic.mics[0].runs == 1)
    assert not mic.until(lambda: any(e["what"] == "request" for e in island._EVENTS), 0.3)
    mic.said("Hey Argus, open my notes")
    assert mic.until(lambda: any(e["what"] == "request" for e in island._EVENTS))
    assert island._EVENTS[-1]["text"] == "Open my notes"  # and nothing of what was said before the lock
    mic.locked = True
    assert mic.until(lambda: island.S["locked"])
    ears.stop()  # switched off while it's locked: the microphone stays off
    mic.thread.join(5)
    assert not mic.thread.is_alive() and mic.mics[0].runs == 0 and island.S["locked"] is False


def test_a_microphone_that_doesnt_start_is_explained(pill, monkeypatch):
    class Mic:
        def __init__(self, take):
            pass

        def start(self):
            raise OSError("no input device")
    ear = Room().ear
    monkeypatch.setattr(ears, "Mic", Mic)
    monkeypatch.setattr(ears, "Listener", lambda tell: ear)
    monkeypatch.setattr(ears, "_awake", lambda: None)
    monkeypatch.setattr(ears, "allowed", lambda: "yes")
    monkeypatch.setattr(ears, "fit", lambda sound, name="base": 0.0)
    monkeypatch.setattr(voice, "_engine", lambda name: {})
    monkeypatch.setattr(voice, "on_disk", lambda name: "here")
    monkeypatch.setattr(ears, "_ON", {**ears._ON, "thread": threading.current_thread(), "mic": None, "ear": None})
    ears._listen()
    assert island.S["problem"] == "The microphone didn't start: no input device" and island.S["on"] is False and ears._ON["thread"] is None
    voice.PINNED.discard("base")


# --------------------------------------------------------------------------- learning your voice

@pytest.fixture
def lesson(isolated, monkeypatch):
    """A lesson in the pretend room: `small` and `best` say how well each model knows your "Hey Argus", `writes` how they write it."""
    monkeypatch.setattr(ears.Lesson, "FAINT", 0)
    monkeypatch.setattr(ears, "_YOURS", {"limit": ears.LIMIT, "sure": ears.SURE, "names": (), "close": False})
    monkeypatch.setattr(ears, "chime", lambda: None)

    def begin(small=0.5, best=0.3, writes=lambda text, model: text):
        r = Room()
        hey = lambda sound: bool(re.match(r"hey,? ar", r.words(sound), re.I))  # noqa: E731
        r.best = best

        def hear(sound, model=None, prefix="", cfg=None, wanted=lambda: True):
            return {"text": writes(r.words(sound), model), "language": "en", "speech": 0.6, "begins": r.best if hey(sound) else 0.0}
        r.ear = ears.Lesson(vad=lambda block: float(block.any()), fits=lambda sound: 0.0 if not hey(sound) else small.get(r.words(sound), 0.4) if isinstance(small, dict) else small, hear=hear, aside=lambda fn: fn())
        return r
    return begin


def test_three_times_and_one_sentence(lesson):
    r = lesson().play(1, ("Hey Argus", 0.7), 0.3)
    assert r.ear.show()["talking"] and not r.ear.good  # you may not be done yet
    r.play(0.5)
    assert r.ear.show()["said"] == {"n": 1, "ok": True, "why": "", "text": ""} and r.ear.show()["good"] == 1
    r.play(("Hey Argus", 0.7), 0.8, ("Hey Argus", 0.7), 0.8)
    assert r.ear.show()["step"] == "sentence" and not any("sound" in g for g in r.ear.good)  # and the sound is gone
    r.play("Hey Argus, what's the weather tomorrow?", 1.2)
    assert r.ear.show()["said"] == {"n": 4, "ok": True, "why": "", "text": "What's the weather tomorrow?"}
    assert voice.settings()["taught"] is None  # only once you say that's right
    r.ear.right()
    got = voice.settings()["taught"]
    assert r.ear.step == "done" and got.pop("at") and got == {"limit": ears.LIMIT, "sure": ears.SURE, "names": [], "close": False}


def test_you_may_go_on_while_it_works_on_the_last_one(lesson):
    """Each takes it a second or two, the first one longer: people say it three times in a row, and the sentence right after."""
    r, later = lesson(), []
    r.ear.aside = later.append
    r.play(1, *[("Hey Argus", 0.7), 0.8] * 4, "Hey Argus, what's the weather tomorrow?", 1.2)
    assert r.ear.show()["thinking"] and r.ear.show()["good"] == 0 and len(later) == 1
    later.pop()()
    assert r.ear.show()["said"] == {"n": 4, "ok": True, "why": "", "text": "What's the weather tomorrow?"}  # the fourth was one too many
    assert r.ear.show()["step"] == "sentence" and not r.ear.show()["thinking"] and not r.ear.queued


def test_an_accent_gets_its_own_limits(lesson):
    r = lesson(small=0.06, best=0.08)
    r.play(1, *[("Hey Argus", 0.7), 0.8] * 3)
    assert ears._YOURS == {"limit": 0.03, "sure": 0.04, "names": (), "close": False}
    calls = Room()
    calls.ear.fits, calls.sure = (lambda sound: 0.06), 0.08
    assert calls.play("Hey Argus, open my notes", 1.4).heard("request") == [("request", "Open my notes")]
    ears._YOURS.update(limit=ears.LIMIT, sure=ears.SURE)
    calls = Room()
    calls.ear.fits = lambda sound: 0.06
    assert calls.play("Hey Argus, open my notes", 1.4).heard() == []  # before the lesson, that wasn't enough


def test_the_limits_never_go_too_low(lesson):
    """"Hey August" and the like would call Argus too."""
    lesson(small=0.021, best=0.03).play(1, *[("Hey Argus", 0.7), 0.8] * 3)
    assert (ears._YOURS["limit"], ears._YOURS["sure"]) == (ears.Lesson.FLOOR, ears.Lesson.SOFT)
    voice.teach({"limit": 0.0001, "sure": 0, "names": ["Arghus"], "close": False})
    ears._learned()
    assert ears._YOURS == {"limit": ears.Lesson.FLOOR, "sure": ears.Lesson.SOFT, "names": ("Arghus",), "close": False}
    voice.teach(None)
    ears._learned()
    assert ears._YOURS == {"limit": ears.LIMIT, "sure": ears.SURE, "names": (), "close": False}


def test_one_bad_try_doesnt_count(lesson):
    lesson(small={"Hey Argus, um": 0.001}).play(1, ("Hey Argus", 0.7), 0.8, ("Hey Argus, um", 0.7), 0.8, ("Hey Argus", 0.7), 0.8)
    assert ears._YOURS["limit"] == ears.LIMIT and not ears._YOURS["close"]


def test_a_voice_the_small_model_doesnt_get(lesson):
    """Then the best model listens to whatever is said, and only it decides."""
    lesson(small=0.0, best=0.3).play(1, *[("Hey Argus", 0.7), 0.8] * 3)
    assert ears._YOURS["close"] and ears._YOURS["sure"] == ears.SURE
    r = Room(judge=(0.3, 0.9))
    r.ear.fits = lambda sound: 0.0
    r.play("Hey Argus, open my notes", 1.4)
    assert r.heard() == [("called", ""), ("request", "Open my notes")]  # and nothing runs that "stop" could mean
    r = Room(judge=(0.01, 0.9))
    r.ear.fits = lambda sound: 0.0
    assert r.play("please stop that", 1.4).heard() == []


def test_how_the_models_write_your_argus(lesson):
    r = lesson(small=0.05, writes=lambda text, model: text.replace("Argus", "Arghoos") if model == "base" else text)
    r.play(1, *[("Hey Argus", 0.7), 0.8] * 3)
    assert ears._YOURS["names"] == ("Arghoos",) and " Hey Arghoos" in ears._wake() and set(ears.WAKE) < set(ears._wake())
    assert ears._name_in("Hey Arghus.") == "Arghus" and ears._name_in("Hey, ergas!") == "ergas"
    assert ears._name_in("Hey Argus.") == ears._name_in("Hey Rahim") == ears._name_in("Thank you.") == ears._name_in("") == ""


def test_what_isnt_hey_argus(lesson):
    r = lesson().play(1, "What a nice day", 0.8)
    assert r.ear.show()["said"]["why"] == "I heard “What a nice day”. Once more: “Hey Argus”." and not r.ear.good
    r.play("Hey Argus, open my notes and write down what I have to do today please", 0.8)
    assert "Only “Hey Argus”" in r.ear.show()["said"]["why"] and not r.ear.good
    r.play(*[("Hey Argus", 0.7), 0.8] * 3, "what's the weather tomorrow?", 1.2)
    assert r.ear.show()["said"] == {"n": 6, "ok": False, "why": "Begin with “Hey Argus”, and then what you want.", "text": ""}
    r.play(("Hey Argus", 0.7), 1.2)
    assert "in one breath" in r.ear.show()["said"]["why"] and r.ear.step == "sentence"


def test_it_makes_do_or_says_whats_wrong(lesson):
    r = lesson().play(1, *["Good morning", 0.8] * 7, ("Hey Argus", 0.7), 0.8)
    assert r.ear.step == "sentence" and r.ear.show()["good"] == 1  # one good one after eight tries is better than going on for ever
    r = lesson().play(1, *["Good morning", 0.8] * 8)
    assert r.ear.step == "name" and "another microphone" in r.ear.show()["said"]["why"] and r.ear.tries == 0


def test_a_microphone_far_away(lesson, monkeypatch):
    monkeypatch.setattr(ears.Lesson, "FAINT", 0.5)
    said = lesson().play(1, ("Hey Argus", 0.7), 0.8).ear.show()["said"]
    assert said["ok"] and "very quiet" in said["why"]


def test_it_doesnt_hear_itself_in_the_lesson(lesson):
    r = lesson()
    r.ear.says(np.zeros(10, "float32"), 0)
    r.play("Hey Argus", 0.8)
    r.ear.hushed(0)
    r.play(0.6)
    assert not r.ear.good and r.ear.show()["said"] is None
    assert r.play(("Hey Argus", 0.7), 0.8).ear.show()["good"] == 1


def test_a_lesson_with_the_microphone(mic, lesson, monkeypatch):
    """From the page: start, three times, the sentence, that's right. Then it listens for you as usual."""
    r = lesson(small=0.05)
    monkeypatch.setattr(ears, "Lesson", type("Now", (ears.Lesson,), {"__init__": lambda s: ears.Lesson.__mro__[1].__init__(
        s, vad=r.ear.vad, fits=r.ear.fits, hear=r.ear.hear, aside=r.ear.aside)}))
    monkeypatch.setattr(ears, "supported", lambda: "")
    monkeypatch.setattr(voice, "ready", lambda: None)
    mic.lines = r.lines
    voice.save_settings({"wake": True})
    assert mic.until(lambda: island.S["on"])
    mic.thread, usual = ears._ON["thread"], ears._ON["ear"]
    assert not isinstance(usual, ears.Lesson)
    d = ears.lesson("start")
    assert d["on"] and d["step"] == "name" and d["good"] == 0 and d["taught"] is None
    for n in range(3):
        mic.said("Hey Argus", 1.0)
        assert mic.until(lambda n=n: ears.lesson()["good"] == n + 1)
    mic.said("Hey Argus, open my notes", 1.5)
    assert mic.until(lambda: ears.lesson().get("said", {}).get("text") == "Open my notes")
    n = ears.lesson()["said"]["n"]
    ears.lesson("again")
    assert ears.lesson()["said"] is None
    mic.said("Hey Argus, open my notes", 1.5)
    assert mic.until(lambda: ears.lesson()["said"]) and ears.lesson()["said"]["n"] == n + 1  # another answer, so it asks you again
    d = ears.lesson("right")
    assert d["taught"]["limit"] == 0.025 and "step" not in d and ears._ON["ear"] is usual and ears._YOURS["limit"] == 0.025
    ears.lesson("start")
    ears.lesson("start")  # opened twice
    assert ears._YOURS["limit"] == ears.LIMIT  # a new lesson starts from the beginning …
    ears._ON["ear"].asked = 0
    assert mic.until(lambda: ears._ON["ear"] is usual) and ears._YOURS["limit"] == 0.025  # … and nobody finished it
    assert ears.lesson("forget")["taught"] is None and ears._YOURS["limit"] == ears.LIMIT


def test_it_speaks_with_the_most_natural_voice(monkeypatch):
    monkeypatch.setattr(ears, "natural", lambda: [{"id": "x.Piya.premium", "lang": "bn-IN"}, {"id": "x.Tara.premium", "lang": "en-IN"}])
    assert ears._voice_for("Ready.", "") == ["-v", "x.Tara.premium"] and ears._voice_for("Ready.", "Daniel") == ["-v", "Daniel"]
