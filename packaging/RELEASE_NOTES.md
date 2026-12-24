
## Download

| Your computer | Download |
|---|---|
| Mac with Apple Silicon (M1–M5) | `Argus-macOS-AppleSilicon.dmg` |
| Mac with Intel | `Argus-macOS-Intel.dmg` |
| Windows 10 or 11 (64-bit) | `Argus-Windows-Setup.exe` |
| Linux (x86-64) | `Argus-Linux-x86_64.AppImage` |

Not sure which Mac you have? Apple menu > About This Mac: "Chip: Apple M…" is Apple Silicon, "Processor: Intel" is Intel.

**First open:** the app isn't signed with a paid Apple or Microsoft certificate yet.
- **Mac:** open the .dmg and drag Argus to Applications. The first time, if macOS says it can't check Argus for
  malicious software: open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** (on older
  macOS: right-click Argus > Open > Open).
- **Windows:** if SmartScreen appears, click More info > Run anyway.
- **Linux:** `chmod +x Argus-Linux-x86_64.AppImage`, then double-click it or run it.

Argus opens in its own window. To stop it, open the account menu (your name, bottom left) and choose **Quit Argus**,
or close the window. For the code sandbox on Windows, install Docker Desktop.

**Mac keychain:** your data is encrypted with a key kept in the macOS keychain. The first time a new version opens,
macOS asks for your password once: press **Allow**. Argus then keeps the key in a keychain item of its own, so it
doesn't ask again until the next update. Prefer never to be asked? Settings → Security → "Protected file".

**Notifications** come from Argus with its own icon. The first time, macOS asks whether Argus may send them.

**Set-up on a Mac:** the first time, Argus opens a short set-up. macOS asks for what Argus needs to work in your apps, and
you teach it how you say "Hey Argus". After an update macOS may want this again, because the app isn't signed with a paid
certificate: Settings → Desktop apps → **Set up**. If a switch in System Settings is on and Argus still says it's off, take
Argus out of that list with − and add it again with +.

Check a download: compare its SHA-256 with `SHA256SUMS.txt`.
