# Changelog

All notable changes to Argus are listed here. The format follows [Keep a Changelog](https://keepachangelog.com),
and versions follow [Semantic Versioning](https://semver.org): `MAJOR.MINOR.PATCH`. Before 1.0, minor versions may
include breaking changes.

## [0.5.1] - 2026-12-30

### Added
- **A real conversation.** After an answer, Argus keeps listening for eight seconds, so you can go on without "Hey Argus".
  Say "that's all", or nothing, to end it. Settings → Voice → Keep the conversation going.
- **A natural voice.** Argus speaks with the best Premium, Siri or Enhanced voice on your Mac instead of the small robotic
  one, and words its spoken answers like a person would. Settings → Voice.
- **"Hey Argus" (Mac app).** Say it in any app, and what you want: "Hey Argus, add milk to my list". A small pill opens at
  the top of the screen, around the notch if your Mac has one, also over full-screen apps. It shows your words while you
  speak, says what it's about to do, and goes away again when it's done; you never need Argus' own window. You can cut in
  while it speaks, and "stop" stops it. One click switches this on. The microphone then stays on while Argus runs
  (macOS shows its orange dot), but not while the screen is locked. The listening happens on this Mac, and no sound is
  kept or sent. Closing Argus' window keeps it running. Settings → Voice.
- **One set-up for everything (Mac app).** It opens by itself the first time, and later from Settings → Desktop apps →
  **Set up**. One click, and macOS asks for everything Argus needs, one after the other. For what needs a switch in System
  Settings, Argus opens the right page, waits until you've turned it on, and opens the next one.
- **Argus learns how you say "Hey Argus".** You say it three times and then one sentence, and see what Argus understood.
  After that it knows how well your voice fits, which helps with an accent it hardly noticed before. It keeps a few
  numbers and how it wrote its own name, never the sound. You can also do it later, or have it forgotten, in Settings →
  Voice → **Your voice**.
- **Reminders and timers.** "Remind me to call Anna tomorrow at nine", "set a timer for ten minutes", "every weekday at half
  past nine, remind me of the stand-up". When it's time Argus shows a notification and the pill, and says it out loud if
  "Hey Argus" is on. It has to be running for that; what came due while it was closed comes up when you open it again.
  "Which reminders do I have?" lists them.
- **Watch Argus work.** Whenever it works in your apps, the pill shows the app's icon and what it's doing right now
  ("Writing code · 25 lines"), with all steps when you point at it. The app itself gets a frame, a pointer that moves to
  where the work is, and a short note on each step. With "Hey Argus" it also tells you how it's going (**Say how it's
  going** switches that off). On Windows the simpler drawing from before stays.
- **Argus understands you much better.** Speech is now turned into text by the best model that is quick on your computer:
  on a Mac with Apple Silicon a large one that runs on the graphics chip (1.6 GB, downloaded only when you say so). On the
  24 hardest of 48 test clips, all with synthetic voices, it got 7 in 100 words wrong. The small model used so far got
  16 in 100 wrong on all 48. Argus also takes your computer's languages into account instead of guessing one for each
  clip, and lets you finish: a short pause in the middle of a sentence no longer ends it.
- **It knows how your apps are called.** The names of the apps on your Mac go along with the sound, so "open Critter" is
  Krita (16 of 18 names right in a test with synthetic voices, 13 before), and a name that's only just missed, spoken or
  typed ("in Oinkscape"), still finds its app.
- **Better with an accent.** Argus weighs several ways to write a sentence before it picks one. With the two synthetic
  voices that were hardest to understand, one speaking Bangla English and one Indian English, it got 18 in 100 words
  wrong instead of 30.
- **A drawing is looked at before it's opened.** When Argus writes a drawing (SVG), it gets a picture of it (Mac), which you see
  in the chat as well, puts right what doesn't match your request, and only then opens it in the app you named. The
  corrected drawing takes the first one's place; a file of yours, or one from an earlier request, is never replaced.
- **Creative work goes to Claude Haiku.** Drawing, design and 3D take a big model minutes. If you use Argus with Claude, the
  newest Haiku now does them: the same cartoon took it 41 seconds instead of 160. It looks a little simpler; Settings →
  Desktop apps → **Quick creative work** switches this off. The chat now also names the model that really answered, which
  with an older Claude Code can be the generation before the one in the menu.
- **You see a long text grow.** While the model writes a page, a drawing or code for you, the chat, the bar and the pill
  show how far it is ("Writing game.html · 120 lines") instead of nothing until it's all there.
- **The quick commands know their limits.** Argus answers plain commands by itself, without the AI ("what time is it",
  "check my inbox"). It no longer takes a sentence that asks for more than that ("find the word invoice in my notes and
  count it"): with an AI connected, the AI gets it. "Remember that …" now keeps exactly what you said.
- **With Claude Code, Argus asks no more often than with other models.** Remembering something, a goal, a watch or a recipe
  no longer brings up a question of its own. After Argus has read a web page or a mail in the same chat, it still asks.
- **Drawing by hand.** A drag can go through many spots in one stroke, straight or as a smooth line, for drawing apps and
  whatever has no scripting. The button is always let go of, also when you stop it halfway. Work like this takes hundreds
  of small steps, so there is time for them. What isn't finished after 15 minutes stays as it is, and Argus asks whether it
  should go on. In a window that is only drawn, it fills in fields by the word beside them (width, position, a color's code)
  and types over what was there.
- **Argus looks at what it made before it says "done".** After a drawing or a scene it compares the picture with your
  request (is all of it in view, is each part where it belongs, is what it is about to say really there?), puts the worst
  things right, and only then answers. It also tells you in a few words what comes next at each stage.
- **Argus works in spreadsheets, long lists and Finder like you would.** It types a block of cells in one go ("Name, City,
  Budget" and three rows), selects a cell or several files by name, selects words in a text, right-clicks, and reads
  apps that say what's in them only to a screen reader (Numbers, browsers and many others; it switches that off again
  90 seconds after the last look). A long list no longer crowds out the rest of the window. It opens a file named in your
  request in the right app before the model has answered, and works in the window you meant when an app has several.
- **`argus bench apps`: watch Argus do eight everyday jobs in your real apps, timed and checked.** A sum in Calculator,
  nine files sorted in Finder, a form filled in, the best city found in a table, an invoice with a planted instruction in
  it, a chart by month from 500 rows in Numbers, three leads typed into a web form without submitting it, and a text
  corrected from a PDF. All on invented files in the benchmark's own folder; every other app is off limits meanwhile.
  Times that reviewers measured with ChatGPT Skydive on jobs of the same kind are printed next to it, with their source.
  They used other computers and other files, so read them as a yardstick, not as a race.
- **Argus works in any app it can see**, not only in apps that tell the system about their buttons. Many 3D, photo, video
  and sound tools and games draw their own window. Argus now reads the words in a picture of it, on your computer, and
  clicks "Export" by its name there too (macOS reads text by itself, in about a twentieth of a second; on Windows and
  Linux it takes Tesseract). Nothing about any particular app is built in. Asked to "open Blender and make a 3D
  character", it found Blender's script editor by itself, wrote and ran a script, and improved the character from what it
  saw.
- **Any app you have can be named** ("draw a tree in Krita"), not only common ones.
- **Longer texts and code go in exactly as written**, also into editors that indent new lines by themselves.
- **Creative work gets more care**: a drawing, a scene or a page is built in stages you can watch, beginning within
  seconds, and Argus judges its own pictures before it says it's done.
- Number pad keys (`key numpad 0`), which 3D and sound tools use a lot.
- **Work in your apps is now quick, and Argus does more of it by itself.** Ask in the chat, the bar or by voice: "In
  TextEdit, add a line that says eggs and save", "turn off notifications in that window", "what does this say?".
  Argus sends the window along with your request and runs each step the moment the model has written it, instead of
  asking for one step at a time. On five small jobs in stand-in apps with Claude Opus, the first step came after 1 to
  3 seconds instead of 10 to 25, and the whole job took 1 to 4 seconds instead of 16 to 37. Adding a line to a real
  TextEdit file took about 5 seconds; the benchmark's best before was 33.
  - It reads each app's own menus and shortcuts, so it knows apps nobody taught it, and comes with short notes on how
    26 common apps behave (where Return sends, how a slide is added).
  - It keeps the steps that worked, without what was typed, as a hint for the next request like it (encrypted, on this
    computer).
  - **Short commands need no model at all**: "scroll down", "next tab", "undo that", "open Safari", "press cmd shift n".
  - With "Ask before each step" on, it's one question per request.
  - What isn't work in an app goes on to the model you chat with, as before. You don't see the detour.
- **Settings → Desktop apps → Model for app work.** Automatic is Claude Opus when you chat with Claude, otherwise the
  model you chat with. If that one can't see (qwen3:4b, for example) and Claude is connected, Argus asks once whether
  Claude may do the app work. Then your request and what the window shows go to Anthropic; the rest of the chat stays
  where it is. A model on your computer that needs more than two minutes for a step says so instead of keeping you
  waiting.
- **Voice answers sooner.** Your words are turned into text while Argus still listens for whether you go on, and the
  model gets ready when you press the mic or open the bar. In a test with a synthetic voice the text was there 1.0
  second after the last word instead of 1.75.
- **Argus saves the files it writes for you** (`save_file`). Ask for a small browser game, a page, notes or a CSV and
  it saves the file instead of telling you to copy the code: a game or page as one `.html` file you double-click to
  open in your browser. Files go to your Argus folder, or to Downloads, Desktop or Documents when you ask ("save it in
  /download" works). Only text files that don't run anything when opened (no scripts, apps or installers), never over
  an existing file, and never with something that looks like a password or key in it. After Argus has read a web page
  or other outside content, saving outside its own folder asks you first.
- **Designed slides, and decks that open in Keynote.** `make_pptx` now lays out a deck instead of plain bullet
  slides. Short points become cards (two to six on a slide, in a grid) and longer lists become bullets sized to fit,
  on a light, dark or colourful theme with a gradient header and Avenir Next on a Mac. Ask for "a single page" and you
  get one slide: a header band with the title, then the content. A deck, document or sheet you asked for in an app
  (`open_in`: Keynote, Pages, Numbers, PowerPoint, Word, Excel) opens there once it's saved. It follows the same rules
  as opening any app: it opens straight away if you let Argus work in apps without asking each step. Otherwise it
  isn't opened until you OK it, and team agents never open apps. The result says exactly which theme, font and layout it used and that
  there are no pictures, so the reply can't claim a design the file doesn't have.
- **Set up once, then Argus works in your apps on its own** (Settings → Desktop apps → Set up). One button asks
  macOS for everything Argus needs, in one go: Accessibility, Automation of System Events (keys and menus), Screen
  Recording, and your Documents, Desktop and Downloads folders. You answer each macOS question once, and System
  Settings opens at the first switch still off. The card shows each one with a green dot as you allow it, and checks
  again every few seconds while you flip switches. After that, ordinary clicks, keystrokes, menu choices and plans go
  ahead without waiting for you. A plan still shows its steps in the chat. Anything that sends, buys, pays, deletes or
  publishes still asks, and so does code that reaches further than its app. Team agents and your own per-tool settings
  are unaffected. If you'd rather be asked each time, turn on **Ask before each step**.
- **Argus works alongside you on your Mac.** If you're using another app, Argus opens apps behind it and reads, types
  and clicks through Accessibility there, without switching Spaces or taking your keyboard. A step that needs the app
  in front (key shortcuts, most menu commands) waits until you pause typing, brings it forward for a moment, then
  gives the front back to the app you were in. Menu items that open a dialog ("Export…") keep the app in front for you
  to answer. If you typed while an app was in front, Argus says your keystrokes may have gone into it. Found in the
  benchmark: a TextEdit run picked up stray text ("St", "ain"), most likely typed by hand in another app while Argus
  had TextEdit in front.
- **Faster steps after you approve a plan** (Settings → Desktop apps, on by default). Your main model makes the
  plan; once you approve it, a faster model carries out the steps: with Claude Code the same session continues on
  Claude Haiku, with API models your `action_model` (or helper model). Anything the plan doesn't cover still asks. In
  the benchmark, adding a line in TextEdit took 39 s instead of 76 s.
- **Argus remembers menu items that worked** in each app and lists them when it reads that app's window, so it goes
  straight to them next time. Menus whose items change (Window, Open Recent) aren't kept.
- **A plan's steps in one go.** `desktop_do` now also opens documents (`open ~/note.txt`) and chooses menu items
  (`menu File > Save`), besides keys, typing and clicks, and works without "screen and pointer" when no step is at a
  screen position. After you approve a plan, the model doing the steps is told to do each app's steps in one
  `desktop_do` call. A batch of keys, typing and menu items leaves the app behind yours, and takes no screenshot.
- **Settings → Desktop apps → Check setup**: a live test with no AI. It opens a scratch file in TextEdit, types a line, saves it, reads it back from disk, then closes and deletes it, and says exactly what to fix if a step fails.
- **Plan first, then do.** For a task with several steps in desktop apps or media edits, Argus first shows a numbered
  plan: the goal, the steps, the apps, and anything it will send, buy or delete. With **Ask before each step** on, you
  approve it once and the plan's ordinary steps in those apps run without asking again; otherwise Argus goes ahead. Anything that sends, buys, pays, deletes or publishes still asks, and so
  do typing after outside content, other apps, app scripts and project commands. A plan lasts for that message, at most
  30 minutes and 80 actions. Steps it covered show as "by plan" in the audit log.
- **`argus bench desktop`**: a benchmark of real desktop tasks (video trim, image resize, audio extract, TextEdit,
  Keynote, Blender, project tests) on throwaway files in its own data folder, checked automatically, with success,
  time, tool calls and approvals per task and a JSON report. It approves only steps inside the benchmark's folder.
  The report splits each task's time into waiting on the model and running tools, and logs every tool call with its arguments and result.
- **App bridges** (Settings → Projects and tools): Argus edits media and scripts creative apps with their own tools
  instead of clicking through them.
  - `media_run`: ffmpeg, ImageMagick or SoX with an argument list (never a shell). Every file must be named and in
    your allowed folders; URLs, pipes and other protocols are refused; it won't replace a file unless asked. On macOS
    it runs in a sandbox with no network that reads only the named files and writes only the output.
    `media_info` describes a video, audio or image file. If ffmpeg lacks a filter (e.g. subtitles without libass),
    Argus says so and suggests a route that works.
  - `app_script`: Blender (headless, sandboxed on macOS, writes only to the folder you name), Photoshop
    (ExtendScript in the running app) and DaVinci Resolve (its Python API). Both tools ask first and show the command or
    the script, except for what can only add something new when Argus may work in your apps without asking.
  - `project_run`: build and test commands in project folders you add. Asks first unless the command starts with
    one you chose to always allow; chained commands never count, and it asks again after outside content.
- **Voice** (Settings → Voice). Press the mic in the chat or the Argus bar (or ⌘M / Ctrl+M) and speak; Argus listens
  until you pause. Speech-to-text runs on this computer with faster-whisper (in every download; the model downloads
  once) and falls back to your own OpenAI or Groq key only if it isn't installed or you choose it. Clips are never
  stored. Saying just "stop" stops whatever Argus is doing. Answers can be read aloud with your computer's own voices.
- **Live conversation** in the Argus bar (needs an OpenAI key): a continuous voice conversation through OpenAI's
  Realtime model over WebRTC. Argus mints a 10-minute key for the page, so your API key never reaches it. The live
  model can't act itself: it hands each task to Argus (`ask_argus`), which runs it with the usual tools and
  approvals, can look at the app in front only with the screen switch on (`look_at_screen`), and can stop Argus.
  The desktop app now declares microphone use and lets only its own local page use the mic (never the camera).
- **Screen and pointer** (Settings → Desktop apps, off by default): Argus can look at an app's window and click, drag,
  scroll and type at positions in it, for apps whose controls it can't read (photo, video and sound editors, design
  tools, games). New tools `desktop_look` (controls first, a screenshot when they aren't enough), `desktop_do`
  (several steps per AI call) and `desktop_click_at`. Before every click Argus checks the spot belongs to the app you
  approved and isn't a blocked app; send/buy/delete/publish buttons always ask, even inside a batch; it waits while you use
  the mouse, and pressing Esc twice stops it; it never types into password fields. Pointer speed: easy to follow, fast or
  instant. macOS, Windows, and Linux on X11.
- **Ask from any app** (desktop app): ⌘⇧Space (Ctrl+Alt+Space on Windows) opens a small Argus bar over the app
  you're in. **Show me** draws a pointer, rings, arrows and a caption over the app and moves to the next step when you
  click where it points; it can't click or type. **Do it** does the task, and a ring shows where each click lands.
  Approvals and Stop are in the bar, which steps aside while Argus works. The drawing layer lets clicks through and is
  left out of screenshots. Shortcut and drawing settings in Settings → Desktop apps; also File → Ask from the bar.
- **macOS permissions in Settings → Desktop apps:** shows whether Accessibility and Screen Recording are allowed, and
  "Allow in macOS" asks macOS and opens the right System Settings page. Turning a switch on asks macOS straight away,
  so Argus is already in the list (macOS only lists an app after it asked).
- `desktop_open` can open a document in an app (`file`), e.g. a deck Argus made in Keynote, instead of typing a path
  into the app's Open dialog. Files that run code (scripts, apps, installers) are refused.
- **Save, Export and Open dialogs work the same in every Mac app.** Argus types the full path of the file, which goes to
  the folder and fills in the name, and reads only the dialog in front instead of the window behind it. A folder that
  doesn't exist is said before anything is pressed. Hidden and system folders need your OK.
- **Commands without an AI:** Argus understands everyday requests in English, Bangla and Banglish with no model
  (dates, periods, amounts, invoice lines, names), runs what it is sure of through the usual approvals, answers
  offline when no AI can be reached, asks for anything missing, and learns phrasings the AI handled. Settings
  `understand`, `understand_learn`, `date_order`.
- Connected apps can describe their MCP tools for the offline engine with `_meta["argus/intent"]`.
- CI can send an `argus-updated` event to the repositories in `ARGUS_DOWNSTREAM_REPOS` when `main` passes its tests.
- **Browser API** (Settings > Browser API, docs/BROWSER_API.md): your own code and other AI tools can use Argus'
  browsers through an MCP server at `/mcp` and a REST API at `/bip/v1`, with keys that have scopes (click and type;
  buy/send/submit; links; DevTools), limits (browsers at once, hours a day) and allowed saved sign-ins. Includes
  extract, scrape, crawl (follows robots.txt), search, file uploads and downloads. The same rules as Argus' own
  browsing apply, and every key action is in the audit log.
- **CAPTCHAs and bot checks go to a person:** Argus detects reCAPTCHA, hCaptcha, Cloudflare and other human checks,
  pauses the session and notifies you. You (or someone you send a link to) take control, solve it and hand it back.
  Argus never solves or works around these itself.
- **Shared-browser links:** a link to watch a session live, or for someone to sign in or finish a step in it without
  an Argus account. Links expire, are stored hashed and end when used. Live view has a new **Share** button.
- **Pace per site and backoff** (Settings > Browser): one page load per site per second by default, and a pause when a
  site answers 429 or 503, for as long as its Retry-After asks. No proxies.
- **DevTools sessions:** keys with the DevTools scope can drive a session of their own with Playwright or raw CDP.
- **Signed agent identity (Web Bot Auth):** Argus' browsers can sign every request with an Ed25519 key (RFC 9421), and
  Argus serves the public key at `/.well-known/http-message-signatures-directory`, so sites and CDNs such as
  Cloudflare can recognise and allow it on purpose. Off by default; Settings > Browser, with a Check button.
- **Low-memory reading mode:** one-off reads skip images, video, fonts and other sites' requests (BBC News: about
  386 MB down to 89 MB per browser) and read again in full if almost nothing came through. `"lite"` on sessions.
- **Memory to keep free** (Settings > Browser, 700 MB by default): Argus pauses the idlest browser or says no instead
  of slowing the computer down. Up to 200 browsers at once (was 30), also via `ARGUS_MAX_SESSIONS`.
- **Workers:** more Argus servers for more browsers. Sessions and one-off reads move to the roomiest worker when the
  main Argus is full; keys, limits and the audit log stay on the main one. Settings > Browser API > Workers,
  `ARGUS_POOL_WORKERS`, `ARGUS_WORKER_KEY`, and `deploy/docker/compose.pool.yaml`.
- **Keep a browser ready** (Settings > Browser) and a Docker setup for servers (`deploy/docker/`).
- **Page outcomes:** every page load says whether it got the content, a human check, a refusal, "too many requests",
  not found or a site error, even when Chrome shows its own error page. Extract and crawl return the outcome instead of
  an error page's text; crawls stop at the first refusal. The Browser page has a per-site table.
- **Structured data by CSS selector:** `fields` on `extract` and a `fields` action, no AI model needed.
- **Sessions that end by themselves** (`ttl_minutes`) and **safe retries** (`Idempotency-Key` when opening a session).
  Temporary sessions now close after 30 minutes even if a request dies. Page bytes are counted per key.

### Changed
- **Claude answers sooner.** With **Effort** on Auto, Claude Code used to think as hard as you've set it for your own
  coding, which can mean minutes for a small thing. Auto is now low by voice, medium in a chat and high with **Think**.
  What you pick yourself stays, and scheduled teammates keep Claude Code's own setting.
- **No question at every step.** Steps in your apps no longer ask by default; the setting **Ask before each step** brings
  that back. Argus still asks before it sends, buys, deletes, publishes, installs or replaces a file.
- **Use your mouse, and Argus waits.** Moving it used to end the job. Now Argus lets you, then goes on, and looks at
  the window again first if you clicked or typed in it. Esc twice, "stop" and the stop button end it.
- **The screen locks or you close the lid: Argus waits** until you unlock it, for up to ten minutes, looks at the app
  again and goes on. After that it stops, so nothing moves by itself when you come back later. The display stays on
  while it works.
- **What Argus has read counts only where it matters.** Before, any window it had read made it ask before it typed code
  or into web pages for the rest of the chat. Now only content from outside does (web pages, mail, chats, documents that
  were downloaded or sent to you), and not for working on in that same place.
- **Spreadsheet formulas that reach the internet or another file ask first**, and so does a single line of code typed into
  an app that runs it. Ordinary formulas don't.
- **Opening a program from a Finder window asks first**, as opening it any other way does.
- **Code Argus types into an app that may run it** goes ahead as long as it stays inside that app. If it can reach your
  files, other programs or the internet, or would close or empty what's open, Argus asks, says what it uses and shows it.
- **Drawn buttons ask too.** In windows that draw their own buttons Argus reads what's under a click first, so Delete,
  Send or Buy ask there as well.
- Asked for something while your screen is locked, Argus says so at once instead of trying.
- **What asks first when Argus works on its own.** New: Return and line breaks in chat apps (they send), the send
  shortcuts of mail apps, any shortcut that the app's own menus call Send, Delete or the like, Return when it would press
  such a button in a dialog, "Replace" when a file would be overwritten, "Don't Save", and Return in a web page's text
  field. No longer: typing into an ordinary app after Argus read a window, which asked for nearly every task. Typing
  still asks in browsers and in editors with a terminal once Argus has read outside content somewhere else. The Format button in Pages,
  Numbers and Keynote no longer counts as formatting a disk.
- **Downloads include on-device speech-to-text, so voice works with nothing to install**, and they are bigger: about
  23 MB on Apple Silicon, 37 MB on Intel Macs, 40 MB on Windows and 60 MB on Linux more than 0.5.0's 325, 327, 221 and
  299 MB (Apple Silicon measured on a local build; the others estimated from the package sizes and each installer's
  compression). The release build installs `requirements-voice.lock` (faster-whisper, CTranslate2 and PyAV, pinned)
  next to `requirements.lock`, and the smoke test now fails an app whose speech-to-text is missing or won't load
  (`--no-voice` for a build without it on purpose). If it's ever missing, Settings → Voice says to download Argus
  again, not to run `pip install 'argus[voice]'`, which an app can't do and which, in a Python without Argus, installs
  an unrelated PyPI package also called argus. From source: `.venv/bin/pip install -r requirements-voice.lock`. The
  small speech model still downloads once, the first time you talk (about 140 MB).
- **Settings is simpler.** Desktop apps, Models and Learning are plain rows: the name and one line on the left, the
  switch or menu on the right. Rarely used parts (which apps, what Argus sees) fold away. Dropdowns are drawn like the
  other fields, with rounded corners and a small chevron, instead of the square macOS box.

### Fixed
- **Windows:** files you name by their path (`C:\Users\…`) are found, the media tools check such paths against the folders
  Argus may use, and saved files keep plain line endings.
- **"Hey Argus" does everything Argus can.** Spoken requests for research, your team, goals, inbox, reminders and new documents
  were tried in the app that happened to be in front. They now go to Argus itself. Thorough work gets the time it needs: you
  hear the main finding, and the full answer is on screen.
- **Deep research is much quicker.** Its searches and pages are read at the same time, one slow site no longer holds up the
  rest, and it doesn't wait for a slow local model to plan them.
- macOS 27 calls the Accessibility page "Device Control and Data Access". Argus now uses the name your Mac shows.
- The website, the update check and all links use the project's address on GitHub, github.com/thesadad/argus. The website is
  new, with a comparison with ChatGPT Skydive and a guide to voice control.
- **"Blender is running but won't give me a window."** macOS hadn't allowed Argus to control apps yet, and Argus took the
  empty answers for an app without a window. It now says what is missing, with a **Set up** button right there, and goes
  on by itself once you've allowed it. Set up also explains the **+** under Apple's list, for when Argus isn't in it.
- **Argus gave up on apps that are slow to start.** It waited five seconds. Now one that is still
  starting gets up to a minute.
- **Clicks got lost in Blender and other apps that draw their own window**, mostly right after the pointer had rested on
  another button. Argus pressed the moment it arrived, before the app had noticed what was under the pointer; what came
  next then went to the wrong place. It now rests on the button for a tenth of a second, as a hand does.
- **Shortcuts didn't work in Blender and other apps that watch the keyboard themselves**: cmd+a typed an a. Argus now
  presses the Command key itself, as a hand does.
- **Code came out with doubled indentation** in editors that indent new lines on their own, when Argus wrote in stages.
- **Pictures of an app could show more than the app** (Mac). While its window changed size Argus fell back on a picture of the
  whole screen, and whatever lay over the window was in it, too. A picture now holds the app's own windows and nothing
  else, and Argus waits until the window stands still. In full screen it saw only the app's toolbar; now it's all of it.
- **A button's tip was taken for the app's window.** While one was showing, Argus looked at the tip instead of the app.
- **A message in the corner of the screen could leave a crash report** when a scheduled job outside the app sent it.
- **Argus tried to draw in a window far too small for it.** It now makes such a window larger before it begins, also in
  apps that take a new size only bit by bit.
- **"I'll remind you" was an empty promise.** With Claude Code as the model, the reminder went to Claude Code's own scheduler,
  which ends together with the answer. Argus now keeps reminders itself. It also starts Claude Code without any of its
  built-in tools, more than twenty of which had passed Argus' rules by; `claude_code.allow_builtin_tools` still adds those
  you name.
- **Asked for a drawing, Argus said that no image generator is set up.** Now it draws it itself and saves an SVG. Only for
  what must look like a photo does it need one.
- **A spreadsheet could fail with "Cannot convert…"** when the model listed the sheets by name or gave rows as records.
- **Asked to draw someone famous, Argus made up somebody else.** Now it draws a friendly cartoon of the person you named.
- **Files went to the Desktop without being asked to.** What Argus makes for you goes to your Argus folder unless you name
  another one.
- **"Done." when nothing had been done.** If the connection to the model broke, for example because the Mac went to
  sleep, the empty answer was reported as success. Argus now picks up where it was, or says that no answer came back.
- **Answers with more than one line were cut to the first** when Argus worked in apps.
- **Keys can't end up in a password field.** Argus keeps its hands still while an app asks for your password or while
  the screen is locked, and goes on afterwards.
- **An English request could be answered in German** when a name or the text in the window looked foreign.
- **Shift or Command could stay "held down"** after Argus used a shortcut, so your next click or key did something else.
- **"Saved" now means saved.** Argus looks at the file itself, and says so when an app asks a question first or didn't
  save. Before, it could report a save that hadn't happened. That goes for new files too: after Save in a dialog, it
  waits until the file is there and complete, and passes on "already exists, replace it?".
- **Shortcuts follow your own keyboard.** Argus pressed keys where a US keyboard has them. On a German one, cmd+z came out
  as cmd+y (redo instead of undo), cmd+- as something else, and shift+6 put an & where a ^ was meant.
- **A button could be pressed twice.** macOS sometimes reports an error for a press that worked, such as Save when the
  app then asks about replacing a file. Argus clicked again with the pointer. It now looks at whether the app reacted.
- **Argus' own helper processes no longer take the keyboard** from the app being worked in, which made shortcuts and typing
  go nowhere.
- **Update offers and tips in the way get "Later" or "Close"**, not "Install", "Skip this version" or "No thanks": those are
  for you to decide.
- **`argus bench` closes only its own test documents**, one by one, also when macOS reopens yours along with the app. It no
  longer opens your Argus data either, so macOS doesn't ask for the key to it.
- **A click on a file's name in Finder opened it** instead of selecting it.
- **Text went to the wrong place**: into a sidebar's search field instead of the sheet, after a cell's old content instead
  of over it, or into the window you were in when an app was slow to come forward.
- **An app that had quit by itself couldn't be used again** until Argus was restarted (macOS quits apps without windows).
- **Every click by position was refused on newer macOS versions**, with "that spot is on Dock". macOS keeps an invisible
  window of the Dock over the whole screen. Argus now asks macOS which app a click would really hit.
- **"You moved the mouse" when you hadn't.** In a busy app the pointer arrives a moment late, and Argus took that for your
  hand and stopped after its first click.
- **"Show me" and the rings that show where Argus clicks appear with Claude as the brain.** They were drawn in a process
  that has no window on your screen, so nothing showed.
- **An app Argus had just opened could count as not running**, so it waited 5 seconds and then couldn't read it.
- **Typing in apps without a text field** (Calculator, drawing tools with single-letter shortcuts) sent only the first
  character. Short text now goes key by key.
- **Saving could hang forever** when macOS didn't answer whether Argus may script the app (an app with an alert open, for
  example). Argus now waits a moment and uses the normal shortcut.
- **Claude knows what was said while it wasn't part of the chat**: work in apps, or messages answered by another model
  before you switched to Claude. Replies through Claude Code also end 1 to 2 seconds sooner, because it no longer sums up
  every turn with an extra request.
- **With Claude Code as the brain, buttons like Send and Delete in your apps were pressed without asking.** This
  happened once "Ask before each step" was off, as Set up leaves it. The process that runs Claude Code's tools had read
  the window; the part of Argus that approves steps had not, so a "Send" button looked like any other. The reading now
  comes along with the question. Your yes counts only for what the button said then: if it says "Delete" when it's
  pressed, you're asked again. API and local models did ask, except when a chat went on after a restart and reused a
  button's old number. A button nobody has read is no longer pressed at all.
- **No model could see your apps.** With "See the screen and use the pointer" on, Claude got only the name of the
  screenshot's file. With an API model the reply ended in an error, because Argus' own file rules refused its own
  screenshot. Both now get the picture itself. Claude also looks at photos you attach by itself, instead of getting a
  description from your helper model, often a small local one that can't see. A `vision_model` you set is still asked.
- **Clicks by position were always refused with Claude Code as the brain**, as if you had declined them. They work now,
  and Claude is told when it has to look at the window first. Pictures of tall and square windows are also sized so
  that Claude doesn't shrink them again, which would shift the positions it gives.
- **With Claude Code as the brain, browser steps that should ask you first ran without asking.** Pressing Enter in a
  form, clicking a button like "Place order" or "Delete account", typing into a form after reading a page, and any
  click or typing on a site on your `browser.ask_domains` list went ahead straight away: Argus let Claude Code use its
  browser tools without checking, and Claude Code never asked you. Argus now checks each browser step itself. Ordinary
  steps still go ahead without a prompt, and the ones above ask you. Where nobody can be asked, such as `argus-api`
  without `api_allow_ask_tools`, a step that needs your OK is refused instead of run.
- **With Claude Code as the brain, a step that needs your OK could run without asking when Claude Code skipped its
  own prompt.** Claude Code doesn't ask before a tool it may use without asking: one Argus pre-approves, such as
  `app_script` once your policy has `apps: allow`, or one your own Claude Code settings allow. Argus's MCP server
  assumed you had been asked, so a Blender or Photoshop script that Argus wants you to check after it has read a web
  page ran straight away. The server now runs a step that needs your OK only when Argus said yes to that very call.
  If Claude Code didn't ask, the server asks you through Argus. A step Claude Code did ask about still asks you only
  once.
- **Argus said it couldn't create files.** Asked to save a game it had written in Downloads, qwen3:4b answered that
  security rules stopped it and told you to copy the code by hand. It had no tool for a plain file, and nothing told
  it otherwise. Every model now has `save_file`, small local models always get it, and Argus tells the model it can
  create files.
- **A Mac app you built yourself asked for its permissions again after every rebuild.** macOS ties Accessibility,
  Screen Recording, Automation and folder access to the app's signature, and the build signed ad-hoc, which changes
  with every build. `packaging/build.py` now signs with your Apple Development identity when your keychain has one (or
  the one in `ARGUS_SIGN_IDENTITY`): the nested code first, then the app, with the hardened runtime. Allow the
  permissions once more for the first build signed this way; after that, rebuilds keep them. Without an identity, as on
  GitHub's machines, the app is ad-hoc signed as before.
- **Small local models couldn't work in an app you named.** Asked to "make a single page ppt in keynote", qwen3:4b
  saved a plain file and described a design it didn't have. To fit a small model's context, Argus sends it only the
  tools that match your words. Common words like "you", "what" and "make" crowded out the app tools, so it had no way
  to open Keynote. Now when you name an app (Keynote, Pages, Numbers, TextEdit, Blender and other installed apps,
  spotted only when you mean the app: "a keynote speech" doesn't count), it gets that app's tools and a short note on
  how to do the job there. A follow-up like "make it more colourful" stays with that app. A new deck opens in the app
  even if the model leaves out `open_in`. Every model is told to say only what the tool result says it made.
- **An empty reply from a small model left the chat blank** ("whats the update?" came back with nothing). Argus now
  asks the model once more, as Argus and not as you, before it reports an empty answer.
- **Voice in a desktop app built with on-device speech-to-text said "couldn't turn that into text (NoSuchFile)"**
  for every clip. The build left out faster-whisper's voice-activity model. The build now includes it, and the smoke
  test loads it.
- **Cursor moves, select-all and save brought the app to the front**, taking 3 to 10 s each while you worked in
  another app, and your typing could land in it. On macOS Argus now moves the cursor and selects through
  Accessibility and saves through the app's own scripting, with the app left behind yours: about 0.05 s per move and
  0.3 s per save. ⌘End and End go to the end as in most apps (in Mac text views they only scroll, which once made
  Argus type a line at the start of a note).
- Screenshots of an app opened behind yours failed with "no visible window". The app now comes forward just for the
  picture, then goes back. Without Screen Recording permission Argus says so without moving anything.
- `argus bench desktop` left a copy of its deck open in Keynote after every run (a .pptx opens there as an untitled
  document). It now closes the documents its tasks opened.
- **Typing right after opening a document could go into another one** of the same app that was already open: Argus
  waited for any window of the app, not that document's. It now waits until the front window shows the file it opened
  (for a file the app imports, like a .pptx in Keynote, a new window).
- **Menu items under Format asked first** (Format > Bold, Format > Make Plain Text): the check for commands that send
  or delete matched the menu's own name ("format", as in erasing a disk). It now checks the item and its submenus, so
  Edit > Delete and File > Share > Mail still ask.
- **Argus couldn't bring an app to the front while you were working in another app, or thought it had failed when it hadn't.** macOS 26+ refuses focus requests from background processes, and AppKit's own answer about which app is in front goes stale without an event loop (Argus's server has none), so typing and keys stopped with "macOS kept another app in front". Argus now falls back to System Events to bring the app forward and checks the front window with the window server.
- **`desktop_do` reported its steps as an error when only the screenshot afterwards failed** (for example, Screen Recording not allowed), so the AI did them again. It now says the steps were done and that there was no picture.
- **Typing and keys in a batch (`desktop_do`) could go nowhere, or to another app, while Argus said "Done".** Argus asked macOS to bring the app forward but never checked; on recent macOS the app can look active while its window never gets the keyboard, so posted keys were dropped. Typing in a batch now goes into the app's own text control through Accessibility (as `desktop_type` already did) and is checked afterwards; keys go through System Events, which delivers them to the window in front; and every key and typing step first checks the app is still in front, stopping with an error if not.
- The benchmark marked a correct "2 passed, 0 failed" answer as a failure because a later remark said "no config file". It now judges pytest's counts, or else the answer's first sentences.
- `argus bench desktop` crashed at the end when the Mac locked during a run: closing the test documents timed out and stopped the cleanup, so no report was written. It now keeps the display awake while it runs, reports a task the lock interrupted as interrupted rather than failed, and keeps its files (saying where) if it can't close the documents.
- **"Click the app's window" when the Mac was locked.** Typing and keys in a desktop app failed with advice that
  couldn't help; Argus now says the Mac is locked and to unlock it.
- **Local models answered with nothing when Argus had many tools.** All tool descriptions (~16k tokens) filled
  Ollama's 16k context window. Local models now get the ~20 tools that matter for the conversation, with short
  descriptions, and an empty answer is reported instead of ending silently. `ollama/` models now go through Ollama's
  chat API (`ollama_chat/`), since the other route drops tool calls.
- **Desktop app control on macOS rebuilt on the Accessibility API** (`argus/macax.py`) instead of AppleScript, after
  testing it on real apps:
  - Reading a window takes ~0.05 s instead of ~2 s.
  - Typing kept accents, emoji and line breaks only by accident: "ünïcødé ✓" came out as "ünacøda a" and new lines
    were dropped. Text now goes in exactly, straight into the field, even while the app is in the background, and the
    reply shows what the field now says.
  - A window on another Space came back as "no open window"; Argus now brings the app forward, and an app with no
    window says how to open one.
  - Controls are acted on as they were read: if the window changed in between, Argus finds the same control again or
    says to read again, instead of clicking whatever now sits at that position.
  - Menus match loosely ("Open..." finds "Open…") and a missing item lists what the menu has, instead of
    "Can't get object (-1728)".
  - macOS 14+ won't let a background app pull another to the front; Argus now asks the app itself, and says plainly
    when macOS still keeps another app in front.
  - Key names like "Command+Z", "⌘", "arrowleft" and "pgdn" work; scrollbars and rulers no longer fill reads;
    checkboxes read as on/off.
  - For Keynote, Pages, Numbers and Office files, whose pages can't be read control by control, Argus is told to write
    the file with its document tools and open it in the app.
- **Speaker notes, and Word headers, footers, styles and comments, failed in the built app** (since 0.4.0): python-pptx
  and python-docx reach their templates through a folder that wasn't in the app. The build now keeps those folders.
- Messages about turning on desktop control pointed at "Autopilot → Apps", which no longer exists. They now say
  Settings → Desktop apps, say that only you can turn it on, and name the app macOS lists (Argus, or the terminal or
  Python it was started from).
- A crawl that stopped at a human check returned the session for a person to solve, but had already closed it.
- Installs that weren't editable (Docker, `pip install .`) were missing the browser host (`argus.bip`) and the
  offline understanding engine (`argus.understand`).

## [0.5.0] - 2026-12-13

### Added
- **Sign in to connected apps (OAuth):** remote MCP servers that need your account (Notion, Linear, Atlassian and
  more) now work: press **Sign in** on the app's card, approve Argus on the app's own page, and you're back with it
  connected. Argus registers itself (or uses your own OAuth app), uses PKCE, stores the tokens encrypted and refreshes
  them; **Sign out** forgets them. In a terminal: `argus mcp login <name>` and `argus mcp logout <name>`. Notion is
  now the hosted server; Linear and Jira/Confluence are in Popular apps.
- **App directory:** search the official MCP Registry from **Settings > Connected apps**. Each result shows its
  publisher (✓ when they proved they own the domain) and opens the add form filled in, with the keys it needs as fields.
- **Recipes** (Board > Recipes): save automations of a few steps, each done by a teammate and handing its result to
  the next. Describe one and press **Plan it**, or build it by hand; run it now or on a schedule; each run can notify
  you, email you and update a shared page. The assistant can list and start recipes.
- **Shared pages:** turn a report (Drive > Share as page) or a recipe's latest result into a web page behind an
  unguessable link: no scripts, nothing loaded from other sites. Turn pages off, make a new link, download them as
  one `.html` file or delete them in **Settings > Shared pages**.
- **Shared team mode:** invite people in **Settings > People** with a one-time link. Roles (admin, member, viewer)
  are enforced by the server; members can be allowed to approve what the team sends out. Each person has their own
  password and private chats, and nobody but you gets your personal side (profile, memory, notes, inbox, calendar,
  knowledge graph, local files, desktop, browser logins), in chats or in jobs they give teammates. Approvals and
  sign-ins are logged with who did them.

### Changed
- **Phones and small windows:** Settings opens each section full screen with a back button (before, tapping a
  section opened it below the bottom of the screen). Dialogs rise from the bottom as a sheet. The app uses the
  screen's visible height, so Safari's toolbar no longer covers the message box, and tapping a text box no longer
  zooms an iPhone in. Copy, feedback and delete buttons show on touch screens, and tab rows scroll sideways.
- **Readable work:** Board cards show the step a teammate is on ("Research the top 5", with the goal and step number)
  instead of the instructions it was given. A review reads "Review: approved. ..." instead of "APPROVE". Chat steps
  show plain tool names ("Send email", "Notion: search pages").

### Fixed
- Escape closes the top dialog when two are open; dialogs have a labelled close button.
- "1 sources" now reads "1 source", and a blocked step reads "Blocked: searching the web".

## [0.4.3] - 2026-12-13

The 0.4.2 downloads had the right code but still called themselves 0.4.1; 0.4.3 is the same features with the right
version number (and the first version that updates itself).

### Added
- **Automatic updates for the desktop app:** Argus checks GitHub for a new release now and then, shows a bar when one
  is out, and on **Update now** downloads the file for your computer, verifies it against the release's
  `SHA256SUMS.txt`, installs it (macOS: replaces Argus.app; Windows: silent installer; Linux: replaces the AppImage),
  restarts the 24/7 team service if you use it, and reopens. **Settings > General > Updates**: tell me (default),
  install automatically (downloads in the background, installs when you quit), or don't check. A download that doesn't
  match its checksum is never installed; installing is only possible from this computer; your data is never touched.
- **Connected apps (MCP):** connect Argus to any MCP server, so your assistant and teammates can use Notion, GitHub,
  Stripe, Airtable, Linear, databases and thousands of other apps. Add one in **Settings > Connected apps** (pick a
  popular app, fill in a form, or paste the `mcpServers` JSON from the server's instructions) or with `argus mcp add`.
  Local servers (`npx`, `uvx`, any command) and remote ones (an https URL, with headers such as a bearer token) both
  work. Each tool becomes `mcp__<app>__<tool>`; tools the server marks read-only run freely, anything else asks you
  first unless you set the app to "Run without asking" (it still asks after untrusted content) or "Read only". Turn
  single tools off, check the connection and read the server's log. Tokens are encrypted, scrubbed from tool output
  and refused in tool arguments; tool output is fenced as untrusted; local servers can only be added from this
  computer, and get a minimal environment, never Argus's own.

## [0.4.1] - 2026-12-12

### Fixed
- **Windows:** the app no longer crashes on start (it printed an emoji to a console that can't show one), and saving
  works (no `os.fchmod` before Python 3.13; temporary files are closed before they're renamed or removed).
- **Intel Macs:** the download builds again (the newest cryptography and onnxruntime ship no Intel Mac builds, so Intel
  Macs use the last ones that do).
- Release builds publish whatever built, so one platform can't hold back the others; build and test failures are
  readable on GitHub without signing in.

### Added
- A website: https://thesadad.github.io/argus/

## [0.4.0] - 2026-12-12

### Added
- **Notifications that look like Argus** on every system: native macOS notifications posted by Argus.app (its icon,
  listed under System Settings > Notifications), Windows toasts under the Argus app id, and Linux notifications with
  the Argus icon. They used to show Script Editor's icon on a Mac.
- **Drive**: every report, document and chat attachment in one place, grouped by project, goal, teammate or type,
  with search, a report viewer and "Add files" (saved to your output folder so teammates can find them).
- **Settings page**: profile, company and connections, data-key storage, daily briefing, models, learning, memory,
  knowledge graph, evidence, watches, skills, browser and desktop apps, in one place.
- **Write your own skills** in Settings → Skills (or upload a SKILL.md / .zip); `POST /api/skills`.
- **Browser settings**: which browser (your installed Chrome by default), sessions at once (10 by default, up to 30),
  "Sign in to a site" once for every teammate, and an option to let teammates with full authority use the browser
  unattended.
- **No keychain prompt when Argus opens**: the data key moves into a keychain item the app creates itself (macOS
  never prompts a program for its own items; after an update it asks once), Argus's processes share the unlocked key
  over a private socket only the same program can use (`argus/keyagent.py`), and you can keep the key in a
  protected file instead (Settings → Security).

### Changed
- The sidebar is for your work: Chat, Team, Board, Approvals and Drive. Goals, Today and Alerts are tabs on the Board;
  the Graph, Autopilot settings and the Browser moved to Settings (the browser still opens by itself when an agent
  uses it). Menus saved by older versions are moved over once.
- The account area is one compact button with a menu (profile, memory, settings, security, theme, sign out, quit).
- The tool picker shows plain names grouped by kind (Research, Browser, Documents, Social…), with a group toggle.
- Reddit search without an account: Reddit now refuses most apps that don't sign in, so Argus says so plainly and
  falls back to finding Reddit threads through web search. Connect a Reddit app for full access.

### Fixed
- **Windows: Argus couldn't save anything** (`os.fchmod` doesn't exist there before Python 3.13, and a temporary
  file was removed while still open). Saving now works on Windows, and retries when another process briefly holds
  the file.
- The sidebar no longer pushes the account button off short windows.
- After an update the app could keep running the previous version's cached scripts; pages now load versioned files.
- App branding: the Mac app's name, version, category and copyright in Finder; the Windows installer's publisher,
  support links and uninstall icon; taskbar grouping on Windows; the Linux desktop entry; PNG and touch icons.
- **BIP, the Browser Infrastructure Platform**: one browser host per install (`argus/bip/`) that the chat, every
  teammate and your scripts share. Sessions with leases and handoff between agents, pause and take-over from the new
  **Browser** page (live view, click and type into the page yourself), suspend/resume and crash recovery from saved
  state, encrypted sign-in profiles, capacity limits with queueing, recording with per-step screenshots, replay
  (stops before anything that needs your OK), observation modes (accessibility, text, DOM, screenshot, network,
  console, combined), metrics and per-agent usage metering, Firefox and WebKit engines, REST + WebSocket API and a
  Python SDK. New tools `browser_session` and `browser_observe`; `argus bip status|sessions|usage|stop`.
- `browser:` config section: allowed, blocked and "always ask" sites, extra "ask first" words, download rules.
- **Personal Intelligence Graph** (`argus/graph.py`) and the **Graph** page: people, companies, projects, documents,
  sites, facts and events with typed connections and sources, fed by the CRM, memories, notes, team reports,
  browsing and your chats (plus "Learn from chats" with the helper model). Browse, search, see a connection map, and
  correct it: edit, merge, link, unlink, delete (never re-added). Tools `graph_search`, `graph_about`, `graph_path`,
  `graph_remember` for the chat and every teammate.
- **Autopilot** page and engine:
  - **Goals** (`argus/goals.py`): objectives planned as steps and worked through by the daemon for days, with a
    checkpoint after every step, budgets (runs, hours, model spend), waits (hours, your OK, an email from someone),
    pause/resume/cancel/skip/re-plan, and Goal cards on the Board. Tools `start_goal`, `goal_status`.
  - **Dynamic teams and review**: a goal can form a temporary team, retired when it ends; with review on, another
    teammate checks each step and its drafts are held until approved, or sent back once with feedback.
  - **Watches** (`argus/watches.py`): pages, news, web searches, inbox and graph, scored for relevance to your graph,
    goals and company; alerts notify you and can become goals. Tools `watch_create`, `watch_alerts`.
  - **Evidence** (`argus/evidence.py`): claims with sources, confidence and conflicts, extracted from reports and
    notes; confirm or reject. Tools `evidence_for`, `check_claims`; Evidence on reports and in the graph.
  - **Skill factory** (`argus/skillfactory.py`): skills from a run, a browser recording, a description or feedback,
    tested in the sandbox and installed after your approval. Tool `draft_skill`; "Save as skill" on reports and in
    the Browser.
  - **Model router** (`argus/router.py`, `router:` config): cheap/strong/local tiers by kind of work, privacy modes,
    rest for failing models, fall-back, and usage and cost per model, kind and goal. The helper model now goes
    through it, and a team run that fails retries once on another brain when fall-back is on.
- **Learning from outcomes** (`argus/learning.py`, Autopilot → Learning): your approvals, edits and rejections become
  lessons in each teammate's instructions (edit, switch off or add your own), approval rates per brain guide the
  router, and dismissed or acted-on alerts tune watch scores.
- **Semantic memory** (`argus/vectors.py`, Autopilot → Memory): search memories, notes, the graph and reports by
  meaning and keywords; local Ollama embeddings or a built-in private embedding; tool `search_everything`.
- **Daily and weekly briefing** (`argus/briefing.py`, Autopilot → Today): meetings with prep from the graph, what
  needs you, goal deadlines and risk against your free hours, hot alerts, conflicts and team activity; tools
  `briefing` and `meeting_prep`; goals get deadlines and an "Add to calendar" file.
- **Desktop app control** (`argus/desktopctl.py`, Autopilot → Apps): read native app windows and click, type, press
  keys, pick menus and take screenshots on macOS and Windows (basic Linux). Off by default, blocked apps, every action
  asks; tools `desktop_*` in the chat only.
- Argus is now positioned as a Personal Digital Workforce + Personal Intelligence Graph.

### Fixed
- Tests never start a real `argus team drain` any more.
- Claude Code's tool server and Argus no longer fight over one Chrome profile: every process is a client of the host.

## [0.3.0] - 2026-12-12

### Added
- **A real browser Argus operates** (`argus/browser.py`, Playwright): opens sites in your Chrome or Edge, numbers
  every link, button and field (frames and shadow DOM included), clicks, types, chooses, presses keys, scrolls, waits,
  uses tabs, downloads files and takes annotated screenshots that vision models also see. 14 tools.
- Browser safety: every request checked against private addresses; consequential clicks, form submits and typing
  after taint ask first; passwords and card numbers are never typed; team runs decline instead of asking.
- `argus browser login [url]` to sign in to sites for Argus yourself; `argus browser install` for Chromium.
- Research, Lead Generation and Assistant teammates can browse.
- **The desktop app has its own window** (WebKit on macOS, WebView2 on Windows) with a menu bar: File, Go (Chat,
  Team, Board, Approvals, Leads), You (Profile, Memory, Knowledge, Skills, Security) and Help. Closing it quits Argus.
- Browser steps in chat have plain-language labels ("Clicked element [3]", "Typed 'owls'").

## [0.2.0] - 2026-12-11

### Added
- **Desktop app for Mac (Apple Silicon and Intel), Windows and Linux**: one-click downloads with Python included.
  Double-click and Argus opens in your browser, signed in. Built, smoke-tested and published by GitHub Actions on
  every version tag, with SHA-256 checksums. Download buttons in the README.
- **Windows support**: Argus now runs natively on Windows 10 and 11. The code sandbox there is Docker Desktop.
- Quit Argus (power button, bottom left) in the desktop app.
- App icons for macOS, Windows and Linux.
- Use-case guide (`docs/USE_CASES.md`) for 18 kinds of users, and a "Who uses Argus" table in the README.

### Changed
- Platform differences (file locks, background processes, opening the browser) live in one module, `runtime.py`.
- Tests also run on Windows in CI.

## [0.1.2] - 2026-12-11

### Added
- Screenshots and a demo GIF in the README (sample data).
- `llms.txt`: a short, accurate summary for AI assistants and search tools.
- CI: tests on Linux and macOS with Python 3.12 and 3.13; issue and pull request templates.

### Fixed
- Argus needs Python 3.12 or newer (the pinned dependencies do). The docs and `pyproject.toml` said 3.10.

## [0.1.1] - 2026-12-11

### Added
- Sign-in page helpers on this computer: **Show my password** on the first visit, the exact Terminal command for
  this install with a Copy button, and **Print a new sign-in link** in the terminal. Off for remote access, behind
  proxies and tunnels, rate-limited and audited.

### Fixed
- The sign-in help pointed at `argus-web --show-password`, which shows the wrong password for installs that use
  their own `ARGUS_DATA_DIR`. The page now shows the command for the running install.
- Browsers that had cached the old logo kept showing it. Logo links now carry the version, so an update always
  shows the current logo.

## [0.1.0] - 2026-12-11

First public release.

### Assistant
- Chat with any model: Claude and ChatGPT subscriptions (no API key), API keys for Anthropic, OpenAI, Gemini, xAI,
  Mistral, DeepSeek, Qwen, Kimi, GLM, MiniMax, Doubao, Tencent, Groq and OpenRouter, or local models in Ollama.
- Model picker grouped by provider, with versioned names, featured models, "More models" and an effort level.
- Real-time research: web, news, images, X, DeepSearch with citations, any link or file.
- Code in a sandbox, documents (PDF, Word, Excel, PowerPoint), image generation, Think mode, personas.
- Personal layer: profile, ranked long-term memory, feedback, your own knowledge base, daily briefing.

### Team
- 16 ready-made teammates on schedules, custom teammates and teams, hand-offs, one chat thread per teammate.
- Board: To do, Working, Needs you and Done, filtered by project.
- Approvals for everything that leaves your computer; minor requests from unattended runs are declined, not queued.
- Connections: email, GitHub (coding teammate with sandboxed clones and reviewed PRs), Stripe, Slack, calendar,
  Reddit, X, Facebook and Instagram.
- Usage-limit handling: pause until reset, resume, optional fallback brain.

### Web app
- Local web app with a first-run password setup, magic-link sign-in, light and dark themes.
- Your own sidebar menu: hide, reorder, and add purpose chats, teammates or project boards.
- Animated owl logo.

### Security
- Policy per risk class, taint tracking, fenced outside content, SSRF guard, secret redaction.
- Sandbox: Docker, macOS Seatbelt or Linux bubblewrap, with no network and resource limits.
- Encrypted storage with the key in the OS keychain, key rotation, wipe, hash-chained audit log.
- No telemetry; LiteLLM's model list is read from the bundled copy.
- About 200 security, behaviour and web tests.

[Unreleased]: https://github.com/thesadad/argus/compare/v0.5.1...HEAD
[0.5.1]: https://github.com/thesadad/argus/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/thesadad/argus/compare/v0.4.3...v0.5.0
[0.4.3]: https://github.com/thesadad/argus/compare/v0.4.1...v0.4.3
[0.4.1]: https://github.com/thesadad/argus/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/thesadad/argus/compare/v0.2.0...v0.4.0
[0.3.0]: https://github.com/thesadad/argus/compare/v0.2.0...v0.4.0
[0.2.0]: https://github.com/thesadad/argus/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/thesadad/argus/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/thesadad/argus/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/thesadad/argus/releases/tag/v0.1.0
