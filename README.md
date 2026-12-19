# Clipboard+ for desktop

*Formerly Clipboard+ and Dictation, and before that Whisper Dictation & Clipboard+.* Download page: https://clipboardplus.apercallc.com/desktop.html ·
Source: https://github.com/tommyqhoang/ClipboardPlus-and-Dictation

Free desktop app for Linux, macOS, and Windows with two features you can use
separately or together:

- **Dictation**: install it once, then **press a shortcut → speak → press it
  again → paste** in any app. Local Whisper by default.
- **Clipboard history**: remembers what you copy (text, links and images) so you can
  search it, star favorites and copy things back. Everything stays on your computer
  unless you choose to sync it with a [Clipboard+](https://clipboardplus.apercallc.com)
  account.

The same icon, menu and workflow on every platform: the app lives in the macOS
menu bar, the Windows system tray, or the Linux top bar and starts at login.
Press **Win+Shift+D** (**Super+Shift+D** on Linux, **⇧⌘D** on a Mac) in any app, talk, press it again, and
notifications tell you it is recording, transcribing, and then ready to paste.

Linux remains the original platform. macOS and Windows support is newer.
Installers exist for all three (see [Quick install](#quick-install)) but
are not code-signed yet, so each asks for one one-time OS security
confirmation on first launch. See [desktop setup](docs/DESKTOPS.md) for
dependencies, permissions, and validation limits.

| Platform | Installed launcher | Microphone | Clipboard (dictation) | Clipboard history capture |
| --- | --- | --- | --- | --- |
| Linux/Wayland | Top bar icon + GNOME shortcut | ALSA/PipeWire via arecord | wl-copy | `wl-paste --watch` where the desktop allows it, otherwise X11 selection events (also under XWayland) |
| Linux/X11 | Top bar icon + GNOME shortcut | ALSA/PipeWire via arecord | xclip | X11 selection events |
| macOS | Menu bar (`/Applications/Clipboard+.app`) | FFmpeg AVFoundation | pbcopy | Pasteboard change count, polled twice a second |
| Windows x64 | System tray + Start Menu | FFmpeg DirectShow | Windows clipboard | Clipboard sequence number, polled four times a second |

Local Whisper is the default. You can select your own compatible local model,
use a local transcription server, or explicitly enable an external transcription
API. External services may charge; no subscription is required for local use.

## Privacy and anonymous diagnostics

The setup flow and **Settings → Privacy** include a single switch, **Share anonymous
crash reports and usage statistics**. It is off by default. Nothing is sent unless
you explicitly turn it on, and you can turn it off at any time.
`DO_NOT_TRACK=1` or `DICTATION_TELEMETRY=0` disables reporting for a launch.

When enabled, usage reports contain a random per-installation identifier, a fixed
event name, approved feature choices, and bounded counts or durations. Crash reports
contain the exception type and frames from Clipboard+ only. Clipboard history,
transcripts, audio, file names and paths, email addresses, API keys, and arbitrary
error text are never sent. The app does not wait for reporting and quietly drops it
when offline. Test runs and CI always disable reporting.

Desktop usage reports reach the Clipboard+ API, which validates the fixed schema and
forwards it to Google Analytics only when its server-side Measurement Protocol secret
is configured. That secret is never included in the app or its installer.

## Quick install

Download the installer for your OS from the
[latest release](https://github.com/tommyqhoang/ClipboardPlus-and-Dictation/releases/latest):

- **macOS**: choose `Clipboard+-macOS-arm64.dmg` for Apple silicon or
  `Clipboard+-macOS-x86_64.dmg` for Intel. Open the matching DMG, quit a running
  copy and double-click **Install Clipboard+** — it copies the app into Applications,
  clears macOS's one-time block for unsigned apps, and launches it. (The app
  isn't notarized yet; without this step macOS 15+ may claim it "is damaged
  and can't be opened." If you instead drag the app yourself, run
  `xattr -dr com.apple.quarantine /Applications/Clipboard+.app` once in
  Terminal before opening it.) Signed and notarized builds skip this step
  once the maintainer's Apple credentials are configured for a release.
- **Windows**: `Clipboard+-Setup.exe` — run it; if SmartScreen shows a
  notice, choose "More info" then "Run anyway" (unsigned unless the release
  was built with signing credentials). x86_64 only; Windows on ARM runs it
  through emulation, untested.
  Installs to your user folder, no admin needed.
- **Linux**: `Clipboard+-x86_64.AppImage` — `chmod +x` it (or check "Allow
  executing file as program" in your file manager), then double-click. No
  package manager, no sudo. Needs FUSE to mount itself (present on most
  desktops already); if it fails to start with a FUSE error, run it with
  `--appimage-extract-and-run` instead. x86_64 only; there is no ARM64 Linux
  build, use the source install there.
  **One system requirement:** dictation records with `arecord` from your
  distribution's `alsa-utils` package (not bundled; already present on most
  desktops). If it is missing, the AppImage prints and shows a notice at
  startup naming the package (for example `sudo apt install alsa-utils`);
  clipboard history works without it.

No Python and no terminal needed. Everything else ships inside the download
(Python runtime and whisper.cpp, plus ffmpeg on macOS and Windows); the only outside pieces are the
Linux `arecord` above and the operating system itself. Licenses of the
bundled components are in `THIRD-PARTY-NOTICES.md`. Prefer a one-line install script instead
(or want to build from a Git checkout)? See
[Build from source](#build-from-source).

Once you open Clipboard+ for the first time, the first-run screens help
the user:

1. Choose what to use: **Dictation**, **Clipboard history**, or **Both** (**Both** is
   selected by default). Only the steps for what you chose follow, and you can change
   it later in Settings.
2. For dictation, setup automatically downloads the recommended free on-device AI: a
   verified 148 MB Whisper model. Setup uses English and your system microphone by
   default; you can change the language, microphone, or transcription AI in Settings
   later. Alternatives are a Whisper model file you already have, or your own AI service
   (OpenAI, Groq, or any OpenAI-compatible `/audio/transcriptions` endpoint). Audio sent
   to your own service may incur charges.
3. Choosing **Clipboard history** or **Both** enables local clipboard history
   during setup. Copies stay on this device unless you connect a Clipboard+
   account; turn capture off any time in Settings.
4. A short walkthrough, and (for clipboard history) an optional card to connect a
   [Clipboard+](https://clipboardplus.apercallc.com) account so the history also
   shows on the website and in the browser extension.

The walkthrough does not begin recording. The microphone starts only when you
press the shortcut (or **Test** next to the microphone, which listens for three
seconds and keeps nothing).

### Everyday use (all platforms)

- **Win+Shift+D** (Super+Shift+D on Linux, ⇧⌘D on macOS) starts recording from any app. Press it again
  to stop. A small bar at the top of the screen shows your voice level while
  it listens, then *Transcribing…* and *Copied*; paste with Ctrl+V (⌘V). Click
  its ■ to stop or ✕ to cancel. The icon turns red while recording. (Set
  `"overlay": false` in `config.json` for plain notifications instead.)
- **Win+Shift+F** (Super+Shift+F on Linux, ⇧⌘F on macOS) opens the clipboard
  history with the search box ready, from any app. Choose another shortcut or turn
  it off in *Settings → Keyboard shortcuts*, where **Test it** checks that a press
  is heard and offers another shortcut when it is not.
- In the window, Ctrl+F (⌘F) searches the clipboard history, Ctrl+, (⌘,) opens
  Settings and Ctrl+W (⌘W) closes it. In the search box, ↑/↓ choose a result,
  Enter copies it, Ctrl+Enter views it in full, Ctrl+S stars it, F2 labels it,
  Ctrl+Delete deletes it and Esc clears the search. Opened by the history shortcut, a
  second Esc closes the window.
- On macOS, **left-click** the icon for recent copies and search; **right-click**
  (or Control-click) for app actions. On Windows, left-click opens clipboard history
  (or the app window when history is off), and right-click opens the menu.
  Linux follows the desktop's tray behavior, usually opening the menu on click.
  Clicking the icon never starts a recording by itself.
- The icon's menu: a status line, Start/Stop, Cancel Recording (while recording),
  Copy Last Transcript (dictation items appear only while Dictation is on),
  **Clipboard History…**, **Pause Clipboard Capture** (for an hour, or until you
  resume), **Clear Clipboard History…**, **Check for Updates…** (Windows and Linux) or
  **Update to X…** when one is waiting (all platforms), **Settings…**, and **Quit Clipboard+**. Windows/Linux keep **Shortcut**
  (presets or *Record New Shortcut…*), **Open at Login** and **Clipboard+ Website…**
  under **More**; macOS keeps these in its right-click menu. **Open at login** is
  also available in Settings on every platform.
- If another shortcut already uses your keys (GNOME gives them to the first one),
  the Dictation tab says which one and offers to take the keys back.
- Your own service's API key is stored in the settings folder as
  `transcription-key`, readable only by your user account. An environment
  variable named by `api_key_env` still takes precedence.

Platform details:

- **macOS**: menu bar only (no Dock icon). The shortcut is a system hotkey, so no
  Accessibility permission is needed; macOS asks for microphone access on the
  first recording. Open at login is the LaunchAgent
  `~/Library/LaunchAgents/com.apercallc.clipboardplusdesktop.menubar.plist`.
- **Windows**: system tray; the shortcut is registered with `RegisterHotKey`.
  Open at login is the `ClipboardPlus` value under
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`.
- **Linux**: Wayland does not let apps capture global keys, so the shortcut is a
  GNOME custom keybinding that runs `~/.local/bin/dictate-toggle --via-shortcut`; changing it
  from the menu updates GNOME. On other desktops, bind that command yourself.
  The top bar icon needs AppIndicator support (built into Ubuntu; an extension
  on stock GNOME). Open at login is `~/.config/autostart/clipboardplus.desktop`.

## Clipboard history

The window has **Clipboard**, **Dictation** and **Settings** tabs (only for the
features you turned on). The Clipboard tab lists what you copied, newest first,
with a preview or thumbnail, how long ago, and where it came from (Desktop,
Dictation or Cloud). Search it, filter by All / Favorites / Images / Text, star an
item, click a row to copy it back, or delete it. *Clear history* deletes text,
links and copied images; with a Clipboard+ account connected it clears
**everywhere** by default (or **this device only**), and it keeps favorites unless
you say otherwise. Cleared items are not brought back by the next sync. Dictation transcripts join
the history too.

A small background service, started and restarted by the tray or menu bar app,
does the capturing; the window and dictation only read the shared database.

### What is stored, and where

- Text and links up to 1 MB each, and images up to 10 MB each (500 MB in total; the
  oldest non-favorite images go first). Files and other formats are ignored.
- By default the newest 1,000 items for up to 30 days are kept; favorites are never
  removed. Change both in Settings, or turn images off.
- Everything lives in the settings folder under `clipboard/`: a SQLite database
  (`clips.db`) and image files, readable only by you. It is **not** encrypted, so
  anything you copy that is not marked secret is stored in plain form.
- Clipboard history captures copies only while it is enabled. **Pause Clipboard
  Capture** stops it for an hour or until you resume.
- Anything a password manager marks secret is skipped and never read: the
  `x-kde-passwordManagerHint` target on Linux, `org.nspasteboard.ConcealedType` /
  `TransientType` / `AutoGeneratedType` on macOS, and
  `ExcludeClipboardContentFromMonitorProcessing` / `CanIncludeInClipboardHistory = 0`
  on Windows. A password manager that does not set these cannot be recognised.
- A copied API key, access token or private key in a well-known format (for
  example `sk-…`, `ghp_…`, `AKIA…`, `-----BEGIN PRIVATE KEY-----`) is skipped the
  same way, so it is never stored or synced.
- Images never leave the computer, even with an account connected.
- **Settings → Delete all clipboard data** erases the database and images on this
  computer (the Clipboard+ account is not touched). Uninstalling keeps your history,
  like every other setting.

### Clipboard+ account (optional)

Connect an account in Settings (or during setup) and the history is mirrored with
your Clipboard+ account, so the website and the browser extension show the same
items without duplicates.

- **Continue in browser** opens the Clipboard+ website. Sign in with Google or
  email, then approve **Connect desktop app**. No password or key needs to be
  copied into the app. A single-use code protected by PKCE returns through a
  loopback callback; only a clipboard read/write credential and your account
  email are saved privately on this computer. You can cancel or retry sign-in.
  The Clipboard+ web and API deployments must include desktop browser sign-in.
- Email/password and **Use an API key instead** remain available as alternatives.
  Keys created manually on the website follow the website's access policy.
- Text and links are sent (up to 50,000 bytes each); images and audio never are.
  Requests go over HTTPS only and redirects are never followed, so the key cannot
  be forwarded elsewhere.
- Sync runs about every minute, five seconds after a new copy, and on **Sync now**.
  Items made elsewhere appear here (never written to your clipboard); favorites and
  labels follow whichever side changed last; deleting an item deletes it in both
  places, and *Clear history → Everywhere* clears the account too.
- The same copy captured by the app and by the extension (a few seconds apart) is
  one item: the Clipboard+ service skips identical content from a different source
  within ten minutes, and the extension merges such an item on pull. That needs the
  updated Clipboard+ service and extension.
- If the account refuses the key, the card says **Reconnect needed** and syncing
  stops until you sign in again. Being offline just retries with a growing delay
  (30 seconds up to 10 minutes). **Disconnect** asks whether to keep the history on
  this computer; the account keeps its own copy either way.
- Existing installs that had connected a key only for dictation no longer upload
  transcripts on their own: turn on Clipboard history and syncing continues.

### Shortcuts

The same keys everywhere, using each system's own key (`cmd` in the code):

| Platform | Dictation shortcut | Clipboard history shortcut |
| --- | --- | --- |
| Linux | Super+Shift+D (desktop keybinding) | Super+Shift+F (desktop keybinding) |
| Windows | Win+Shift+D | Win+Shift+F |
| macOS | ⇧⌘D | ⇧⌘F |

Ctrl+Shift+D was the default before. It did not reach the app everywhere (browsers,
terminals and other apps take it first), so it is now a one-click preset instead, and
anyone who already chose a shortcut keeps theirs. Super/Win/⌘ plus Shift plus a letter
is not a system shortcut on macOS, Windows, GNOME or KDE by default (an app can still
use it: browsers and editors use ⇧⌘D and ⇧⌘F on a Mac, and the shortcut here takes
precedence while it is on). The app refuses combinations the system owns (such as Win+D, ⌘Space
or ⌥⌘D, which shows the Dock) and, on GNOME, reads the desktop's own shortcut list to
warn about a clash before you pick.

**Test it.** *Settings → Keyboard shortcuts → Test it* (also after **Save** in the
recorder, on Home, and in the first-run tutorial) asks you to press the shortcut and
says whether it was heard. If not, it says the likely cause and offers the next
shortcut that can work, one click each, ending with the exact steps to set it by hand.
On GNOME, KDE, Sway and Hyprland the desktop runs
`dictate-toggle --via-shortcut` (or `app.py --clipboard --via-shortcut`); the marker makes
the command record that it was pressed. A binding without the marker still works, it just
cannot report.

## Why use this instead of built-in dictation?

**Free dictation. Your model. Your words.**

- Choose a compatible local speech model, add vocabulary hints, or bring your
  own transcription endpoint. Local mode has no subscription or per-minute fee.
- Recover a failed recording and copy your last transcript without dictating again.
- Use the same configurable workflow across supported desktops.

Not automatically faster or more accurate: results depend on model, hardware,
microphone, accent, and vocabulary. Larger models can help at the cost of speed
and memory. Built-in dictation has tighter system integration and may be better
for immediate text insertion; this app currently copies text for you to paste.
Apple offers [on-device dictation in supported configurations](https://support.apple.com/guide/mac-help/mh40584/mac),
and Windows [Voice Access can work offline](https://support.microsoft.com/en-au/accessibility/windows/voice-access/set-up-voice-access).
Offline operation is therefore not unique to this app.

**Does it shorten or rephrase?** Only if you ask it to. Settings → Dictation has an
optional **Concise drafts** card: connect a local text service or your own HTTPS
service, then choose **Make concise** on a transcript. The original is kept, the
shorter draft is shown for review, and nothing is copied until you choose to. No
text leaves your computer unless you set up a service and ask for a draft. It is
not part of first-run setup; plain transcription is the default.

## Build from source

The downloadable installers above are the recommended path for most
people. These alternatives are for contributors, Linux power users, or
anyone who'd rather review the install script than run a downloaded
binary.

### One-line script (no Git checkout)

Windows automatic installation is x64 only and still needs real-machine
acceptance testing.

macOS or Linux (Debian/Ubuntu, Fedora, Arch, openSUSE), in Terminal:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/tommyqhoang/ClipboardPlus-and-Dictation/main/bootstrap.sh)"
```

Windows x64, in PowerShell:

```powershell
& ([scriptblock]::Create((Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/tommyqhoang/ClipboardPlus-and-Dictation/main/bootstrap.ps1).Content))
```

These commands execute downloaded code: review the bootstrap script first if
you prefer. Administrator permission may be requested by dependency installers;
do not run the entire installation as root. macOS uses Homebrew (installing it
if missing); Linux uses apt, dnf, pacman or zypper and installs only what is missing; Windows requires Microsoft's App Installer/WinGet
and installs Python, FFmpeg, the C++ runtime and a checksum-pinned Whisper build.
The latest released source snapshot is downloaded automatically. Windows installs the checksum-pinned
Whisper 1.8.7 binary; Linux pins its source-build fallback to the matching release
and commit. Git is only needed for that Linux fallback. Dependencies and model
downloads need internet access.

Unlike the downloadable installers, this path installs the menu bar/tray
component (PyObjC and Pillow on macOS; pystray and Pillow elsewhere, plus
python-xlib on Linux) into `~/.local/share/whisper-dictation/venv`
(Windows: under the app folder in `%LOCALAPPDATA%`), so the system Python
is not modified. No shell profile or system `PATH` is silently changed.

For reproducible deployment, set `DICTATION_REF` to a release tag (Windows: pass
`-Ref`). Only tags that publish a checksum are accepted; the quick commands install the
latest release. App snapshots are HTTPS downloads checked against that checksum, not
signed application releases.

### Linux, from a Git checkout

`./install.sh` installs the source in this checkout, including local changes; it
does not select or download a release. The one-line commands install the latest
published release source, while the macOS, Windows, and Linux downloads are
prebuilt from that same tagged app version. Their dependency setup differs by
platform and package type, but they use the same app workflows after launch.

Requires Python 3.10+, ALSA/PipeWire, and a Wayland or X11 desktop (the installer adds `wl-clipboard` and `xclip`).

```bash
./install.sh
```

The installer detects your package manager (apt, dnf, pacman or zypper), installs only the dependencies that are missing (asking for administrator access only then), downloads the base English model,
builds whisper.cpp if necessary, adds Clipboard+ to the application menu,
and requests the optional GNOME shortcut Super+Shift+D. Open the app to complete
the graphical walkthrough. Check the shortcut setup output; headless installations
skip GNOME registration, and with no desktop session (over SSH, or in a container)
the installer says so and the app opens at your next login instead. Use
`--no-packages` when dependencies are already installed.

For a server-only setup, `./install.sh --http` skips the local model and Whisper
build. Configure the endpoint before recording. Existing settings are never
overwritten by installation or `--init-config`.

Other Wayland desktops can bind `~/.local/bin/dictate-toggle` themselves.
For example, Sway: `bindsym $mod+Shift+d exec ~/.local/bin/dictate-toggle --via-shortcut`.
GNOME users change the shortcut from the top bar icon's **Shortcut** menu. The
app re-applies its saved shortcut each time it starts, so
`DICTATION_BINDING='<Super><Shift>v' ./install.sh --no-packages` only lasts when
the top bar app is not used.

## Settings and accuracy

Edit `~/.config/dictation/config.json` (or `$XDG_CONFIG_HOME/dictation/config.json`).
Settings are read on each session, including sessions launched by the desktop
shortcut. This avoids relying on terminal environment variables reaching GNOME.

On macOS, settings default to
`~/Library/Application Support/WhisperDictation/config.json`; on Windows,
`%LOCALAPPDATA%\WhisperDictation\Config\config.json`.
`dictate-toggle --status` prints the active configuration path.

Example local settings:

```json
{
  "backend": "local",
  "model": "/absolute/path/to/ggml-small.en.bin",
  "language": "en",
  "device": "default",
  "threads": 4,
  "prompt": "Vocabulary: PostgreSQL, Kubernetes, Wayland.",
  "voice_commands": true,
  "live": false
}
```

The model must be compatible with whisper.cpp: an arbitrary chat-model name or
API key is not a local speech model. Install another model using
`DICTATION_MODEL_NAME=ggml-small.en.bin ./install.sh --no-packages`, or point
`model` at your own file. An explicit missing model produces an error rather
than silently using a different model.

Downloads are staged in a resumable partial file and checked for a GGML header
before activation. The built-in English and multilingual base models are verified
against pinned SHA-256 digests. For another model, set `DICTATION_MODEL_SHA256`
to a trusted digest; otherwise the installer clearly warns that only the GGML
header was checked. Model files selected in the app are also rejected early when
they do not have a whisper.cpp GGML header.

Larger models trade memory and speed for potential accuracy gains; measure them
on your microphone, accent, and vocabulary. Use a multilingual model with
`"language": "auto"` for automatic language detection. Vocabulary prompts can
help names and specialized terms, but are hints, not guarantees.

An optional `vad_model` path enables whisper.cpp's voice activity detection.
This requires a whisper-cli version supporting `--vad --vad-model` and its
compatible VAD model. Exact digital silence is skipped without inference.
Ordinary spoken words such as “music” are preserved.

With `voice_commands` enabled, “new line” and “new paragraph” become line breaks.
Disable it when you want those phrases transcribed literally.

## Bring your own transcription service

The HTTP adapter sends WAV audio as multipart form data and expects
`{"text": "..."}` JSON. It supports whisper.cpp's `/inference` endpoint and
compatible file-transcription endpoints; it does not support arbitrary chat APIs.

Local server settings:

```json
{
  "backend": "http",
  "endpoint": "http://127.0.0.1:8080/inference",
  "language": "en",
  "live": true
}
```

Run your own whisper.cpp server, for example:
`whisper-server -m /path/to/model.bin --host 127.0.0.1 --port 8080`.
A source install builds both `whisper-cli` and `whisper-server`; packaged whisper.cpp
builds may not include the server, so build that target yourself then. A server retains the model in memory
between requests, avoiding repeated CLI model startup.

For an external compatible provider:

```json
{
  "backend": "http",
  "endpoint": "https://your-provider.example/v1/audio/transcriptions",
  "api_model": "your-provider-speech-model",
  "api_key_env": "DICTATION_API_KEY",
  "allow_remote": true,
  "live": false
}
```

Enter the key in Settings; it is kept in a private `transcription-key` file, not in
`config.json`. The environment variable named by `api_key_env` still takes precedence
when set in the desktop session or a private launcher (terminal exports only apply to
commands launched from that terminal). Keys are never written to command-line
arguments or application logs. Remote endpoints require HTTPS and explicit
`allow_remote` consent. Redirects are rejected so credentials and audio cannot
be forwarded unexpectedly. Failed requests are not automatically retried or
silently sent to another provider.

## Advanced: live preview

Set `live: true`, start recording, and run `dictate-toggle --watch` in a terminal.
Optionally set `preview_notifications: true` to show draft text in desktop
notifications (which may appear on the lock screen).

This is periodic near-live transcription, not token streaming. It transcribes
the latest `live_window` seconds (default 30) every `live_interval` seconds
(default 5), waiting for each result before scheduling another. Drafts are
provisional and never change the clipboard. After stopping, the entire recording
is transcribed once for the final result.

Use a local resident server for repeated previews when possible. The CLI loads
its model per request. Remote preview repeatedly uploads overlapping audio and
can increase charges. A running preview must finish or time out before final
transcription or cancellation completes; recording itself stops promptly.

## Advanced: recovery, diagnostics, and privacy

Normal recovery actions are buttons in the app. The commands below are optional
diagnostics for maintainers and automated environments; users do not need them
for everyday dictation.

```bash
dictate-toggle --status      # JSON phase and recovery status
dictate-toggle --cancel      # stop and discard the active recording
dictate-toggle --transcribe  # retry retained audio
dictate-toggle --copy-last   # recover from clipboard failure without inference
dictate-toggle --discard     # explicitly delete retained audio
dictate-toggle --devices     # list ALSA input names
dictate-toggle --doctor      # validate settings and required files/executables
dictate-toggle --setup       # first-run setup in a terminal (model, microphone, language)
dictate-toggle --record      # start a recording and follow its progress
dictate-toggle --watch       # follow the current session's progress
dictate-toggle --setup-rewrite  # configure the optional concise-draft service
dictate-toggle --concise     # make a concise draft of the last transcript
dictate-toggle --review      # show the last draft next to the original
dictate-toggle --copy-concise   # copy the reviewed concise draft
```

Recordings are bounded to `max_seconds` (default 300, maximum 600), 16 kHz mono
16-bit PCM. The recorder belongs to a supervised session; no process is signalled
using a stale PID file. OS locks prevent concurrent sessions from overwriting
audio, including the background-worker startup window.

Transcripts are atomically saved in `~/.cache/dictation/last.txt`. Current audio
is `dictation.pcm`; failed sessions retain it for retry. Successful sessions
delete audio unless `keep_audio: true`. Retained audio must be retried or
explicitly discarded before starting another recording. Silence preserves the
previous transcript and clipboard.

Unix runtime files, audio, settings and the clipboard history use private permissions. Windows uses
per-user LocalAppData directories and their inherited access controls; do not
override the data directories to a shared location. Transcript text and
provider responses are not written to logs; user-facing errors are in
`--status`. Draft text is removed when the session ends. A hard process kill may
leave retained audio/drafts; these remain private files until explicitly removed
or the next session cleans the draft. Historical logs from older releases are
not automatically deleted.

Environment overrides still work: `DICTATION_MODEL`, `DICTATION_LANGUAGE`,
`DICTATION_WHISPER_BIN`, `DICTATION_WHISPER_THREADS`, `DICTATION_DEVICE`,
`DICTATION_WL_COPY`, `DICTATION_KEEP_AUDIO`, and corresponding
`DICTATION_<SETTING>` names. Boolean overrides accept 0/1 or true/false.
XDG config/cache/runtime paths are respected.

Uninstall with `./uninstall.sh` (macOS/Linux) or `.\uninstall.ps1` (Windows,
PowerShell) after the active session finishes. It removes the installed
command/module, the Start Menu shortcut or GNOME binding, the macOS app bundle,
and stops the clipboard service, retaining models, settings, transcripts,
recoverable audio and the clipboard history by default. Add `--purge`
(`-Purge` on Windows) to also delete all of that plus the account key and
telemetry id; without a flag on a terminal it asks. See also
[Removing a packaged install](#removing-a-packaged-install).

### Removing a packaged install

Your history, settings, account key and models are kept unless you choose
otherwise below (**Delete all clipboard data** in the app erases history first).

- **Windows** (Setup.exe): Settings > Apps > Clipboard+ > Uninstall. It asks
  whether to also delete your data (default: keep); silent uninstalls always
  keep it. The login item is removed for you.
- **macOS** (DMG): double-click **Uninstall Clipboard+** on the DMG (or run it
  with `--purge` to also delete data). It quits the app, unloads and deletes
  its login item (the LaunchAgent `com.apercallc.clipboardplusdesktop.menubar`
  in `~/Library/LaunchAgents`) and removes `Clipboard+.app`. Manually: turn
  off "Open at Login" in the app, then drag the app to the Trash.
- **Linux** (AppImage): run `./Clipboard+-x86_64.AppImage --uninstall` (add
  `--purge` to also delete data, `--delete-appimage` to delete the file). It
  removes the GNOME shortcuts (Dictation and Clipboard history), the autostart
  entry `~/.config/autostart/clipboardplus.desktop` and the menu entry, none
  of which disappear by deleting the AppImage alone. Without a working
  AppImage, `./uninstall.sh` from a checkout does the same integration cleanup.
- **Source install**: `./uninstall.sh [--purge]` (macOS/Linux) or
  `.\uninstall.ps1 [-Purge]` (Windows). `--purge` also deletes the clipboard
  database, the Clipboard+ account key file, the telemetry id, recordings and
  downloaded models; without it they are all kept.

## License

MIT, see [LICENSE](LICENSE). Bundled third-party software (whisper.cpp under
MIT, static ffmpeg under GPL with a source offer) is listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Report vulnerabilities per
[SECURITY.md](SECURITY.md); contributions per [CONTRIBUTING.md](CONTRIBUTING.md).

## Architecture and development

`bin/dictate-toggle` is a small launcher for the standard-library Python runtime
in `lib/dictation.py`. `lib/desktop.py` owns OS-specific commands, paths, and locks.
`lib/app.py` provides the graphical workflow and `lib/app_service.py` keeps its
setup and action logic separate from Tk rendering.
The clipboard history is a separate headless process (`lib/clipservice.py`) that the
tray starts and restarts: `lib/clipwatch*.py` are the per-OS watchers behind one
`Watcher` interface, `lib/clipstore.py` is the only code that touches the SQLite
database and image files, `lib/clipsync.py` is the two-way account sync (pure logic
over the store and a cloud client, tested offline), `lib/clipboardplus.py` is the
account/API client, `lib/clipui.py` the Tk pages, and `lib/clipcontrol.py` the shared
tray/menu-bar supervision. The window and dictation reach the service through the
database, `clip-status.json` and small runtime signal files.
`lib/rewriting.py` owns opt-in text-model requests and review/copy locking;
`lib/workflow.py` provides the read-only session monitor and safe terminal display.
Each recording starts one detached supervisor, which owns
the recorder, control state, optional preview task, and final transcription.
There is no always-running dictation daemon (only the clipboard service runs
continuously, and only while Clipboard history is on). Local CLI and HTTP transcription
share normalization, recovery, and clipboard delivery.

```bash
sh tests/check.sh          # everything CI checks, in about a minute
sh tests/check.sh --full   # also Python 3.10 and a bare install on 5 distributions (Docker)
git config core.hooksPath .githooks   # run tests/check.sh before every push
```

`tests/check.sh` mirrors `.github/workflows/quality.yml`: ruff, `mypy --strict` for
Linux, macOS and Windows (`--platform`), shellcheck and shfmt (from Docker when they
are not installed), and the tests with the 90% coverage floor under Xvfb.

The app icon is generated, not hand-edited: run `python3 tools/make_icon.py` (any
OS, needs Pillow) to rebuild the matching native icon files in `lib/` and `assets/`.

Tests use a subprocess recorder and transcription fixture plus an actual local
HTTP server. They do not establish speech accuracy, hardware latency, or live
GNOME/Wayland behavior. Those require microphone and desktop testing on Linux.

Run the complete isolated Linux gate with:

```bash
docker build -f tests/Dockerfile -t wayland-dictation-quality .
docker run --rm wayland-dictation-quality
```

`tests/benchmark.py` optionally compares a real CLI and resident server using
your model and an existing 16 kHz mono WAV. It performs no downloads.
The server adapter follows the
[whisper.cpp server contract](https://github.com/ggml-org/whisper.cpp/tree/master/examples/server).
