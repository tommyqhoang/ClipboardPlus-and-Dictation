"""Desktop application operations, independent of the window toolkit."""

from __future__ import annotations

import json
import logging
import re
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import browserauth
import clipboardplus
import clipservice
import clipstore
import clipsync
import cues
import desktop
import dictation as d
import hotkeys
import onboarding
import permissions

try:
    import logsetup

    log = logsetup.get_logger("app_service")
except ImportError:
    log = logging.getLogger(__name__)

# Speech-to-text services with an OpenAI-compatible /audio/transcriptions API.
PROVIDERS = {
    "OpenAI": ("https://api.openai.com/v1/audio/transcriptions", "gpt-4o-mini-transcribe"),
    "Groq": ("https://api.groq.com/openai/v1/audio/transcriptions", "whisper-large-v3-turbo"),
    "Other (OpenAI-compatible)": ("", ""),
}


class MicrophoneTest:
    """Listen to one microphone for a few seconds to show a level meter. Nothing is kept."""

    CHUNK = 1600  # 50 ms of 16 kHz 16-bit mono audio.

    def __init__(self, paths: d.Paths, device: str, seconds: float = 3.0) -> None:
        if d.busy(paths):
            raise d.DictationError("Finish the current dictation first.")
        values = dict(d.Config(paths).values, device=device, max_seconds=int(seconds) + 2)
        stdin = subprocess.DEVNULL if desktop.audio_backend(values) == "alsa" else subprocess.PIPE
        try:
            self.process = subprocess.Popen(
                desktop.recorder_command(values),
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **desktop.process_options(),
            )
        except OSError as exc:
            raise d.DictationError("That microphone could not be opened.") from exc
        self.deadline = time.monotonic() + seconds
        self.level = 0.0  # The latest reading, 0 to 1.
        self.peak = 0.0
        self.heard = 0  # Readings with a voice in them.
        self.readings = 0
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        stream = self.process.stdout
        while stream is not None:
            try:
                chunk = stream.read(self.CHUNK)
            except (OSError, ValueError) as exc:
                log.debug("microphone test read failed: %s", exc)
                return  # The device may disappear while the test is running.
            if not chunk:
                return
            self.level = d.audio_level(chunk)
            self.peak = max(self.peak, self.level)
            self.readings += 1
            self.heard += self.level > 0.35

    def done(self) -> bool:
        return time.monotonic() >= self.deadline or self.process.poll() is not None

    def stop(self) -> None:
        if self.process.poll() is None:
            try:
                self.process.terminate()
            except OSError as exc:  # It may have exited between poll and terminate.
                log.debug("microphone test terminate failed: %s", exc)
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    self.process.kill()
                except OSError as exc:
                    log.debug("microphone test kill failed: %s", exc)
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    log.warning("the microphone test process did not exit")
        # stdin is a pipe for the ffmpeg backends (macOS/Windows); close both so a
        # long-running window doesn't leak a descriptor per test.
        for stream in (self.process.stdout, self.process.stdin):
            if stream is None:
                continue
            try:
                stream.close()
            except OSError as exc:
                log.debug("microphone test stream close failed: %s", exc)

    def outcome(self) -> str:
        """none, quiet, faint or good (for statistics; `verdict` says it in words)."""
        if not self.readings:
            return "none"
        if self.peak < 0.15:
            return "quiet"
        return "good" if self.heard else "faint"

    def verdict(self) -> str:
        return {
            "none": "No sound came from that microphone. Pick another one, or check it is on.",
            "quiet": "That microphone is silent or very quiet. Try another one, or raise its level.",
            "faint": "Heard you, but faintly. Move closer or raise the microphone level.",
            "good": "Sounds good. This microphone is ready.",
        }[self.outcome()]


@dataclass(frozen=True)
class Remote:
    endpoint: str
    model: str
    key: str


@dataclass(frozen=True)
class Account:
    """What the account card shows."""

    kind: str  # disconnected, connected or reconnect (the account refused the key)
    email: str = ""
    sync: str = "off"  # off, syncing, ok, offline, error or auth: the service's report
    synced: float = 0.0  # When the account last synced fine (epoch seconds; 0: never)


_KEY_PROBLEMS = {
    "read-only": "That key can’t save to Clipboard+. Generate one with clipboard read and "
    "write access.",
    "write-only": "That key can’t read your Clipboard+ history. Generate one with clipboard "
    "read and write access.",
    "no-access": "That key has no clipboard access. Generate one with clipboard read and "
    "write access.",
    "invalid": "Clipboard+ didn’t accept that key. Copy a fresh key from your account and "
    "try again.",
    "offline": "Couldn’t reach Clipboard+. Check your internet connection and try again.",
}


class Service:
    def __init__(self, paths: d.Paths) -> None:
        self.paths = paths
        self.marker = paths.config.parent / "welcome.json"

    def ready(self) -> bool:
        """Whether the chosen features can be used; dictation needs a model and microphone."""
        if not hotkeys.Preferences(self.paths).features().dictation:
            return True
        try:
            d.Config(self.paths).check(recording=True)
            return True
        except d.DictationError as exc:
            log.debug("setup check failed: %s", exc)
            return False

    def setup_marked(self) -> bool:
        """Whether first-run setup was finished once, whatever the model's state now."""
        return d.read_json(self.marker).get("complete") is True

    def completed(self) -> bool:
        return self.setup_marked() and self.ready()

    def complete(self) -> None:
        d.private_dir(self.marker.parent)
        d.atomic(self.marker, json.dumps({"complete": True}))

    def clipboard_plus_linked(self) -> bool:
        return clipboardplus.linked(self.paths.config.parent)

    def clipboard_plus_email(self) -> str:
        return clipboardplus.read_email(self.paths.config.parent)

    def clipboard_plus_state(self) -> Account:
        if not self.clipboard_plus_linked():
            return Account("disconnected")
        report = clipservice.read_status(self.paths)
        sync = str(report.get("sync", "off"))
        return Account(
            "reconnect" if sync == "auth" else "connected",
            self.clipboard_plus_email(),
            sync,
            float(report.get("synced") or 0.0),
        )

    def _link_clipboard_plus(self, key: str, email: str) -> None:
        try:
            # Whatever account this device was linked to before, the history starts
            # afresh with the new key (uploads are idempotent, so nothing duplicates).
            if self.paths.clipboard.exists():
                store = clipstore.Store(self.paths.clipboard)
                try:
                    store.reset_sync()
                finally:
                    store.close()
        except sqlite3.Error as exc:
            raise d.DictationError("The clipboard history is busy. Try again in a moment.") from exc
        try:
            d.private_dir(self.paths.config.parent)
            clipboardplus.save_key(self.paths.config.parent, key)
            clipboardplus.save_email(self.paths.config.parent, email)
        except OSError as exc:
            raise d.DictationError(
                "Couldn’t save the Clipboard+ key. Check that your settings folder is writable."
            ) from exc
        self.sync_clipboard_now()

    def browser_sign_in(self, flow: browserauth.BrowserSignIn) -> None:
        try:
            key, email = flow.run()
        except clipboardplus.AuthError as exc:
            raise d.DictationError(str(exc)) from None
        if flow.cancelled.is_set():
            raise d.DictationError("Sign-in cancelled.")
        self._link_clipboard_plus(key, email)

    def sign_in_clipboard_plus(self, email: str, password: str, *, create: bool) -> None:
        """Create an account or sign in, then keep only a clipboard read/write key.

        The password and the session token are used for these requests and dropped.
        """
        email = email.strip()
        if not email or not password.strip():
            raise d.DictationError("Enter your email and password.")
        name = f"{hotkeys.APP_NAME} on {socket.gethostname()}"[:80]
        try:
            token = (clipboardplus.register if create else clipboardplus.login)(email, password)
            key = clipboardplus.create_key(token, name)
        except clipboardplus.AuthError as exc:
            raise d.DictationError(str(exc)) from None
        self._link_clipboard_plus(key, email)

    def connect_clipboard_plus(self, key: str) -> None:
        """Link a Clipboard+ account by key. It is saved only once the service accepts it."""
        try:
            cleaned = clipboardplus.clean_key(key)
        except ValueError as exc:
            raise d.DictationError(str(exc)) from exc
        result = clipboardplus.verify(cleaned)
        if result in _KEY_PROBLEMS:
            raise d.DictationError(_KEY_PROBLEMS[result])
        if result != "ok":
            raise d.DictationError("Clipboard+ is having trouble right now. Try again shortly.")
        self._link_clipboard_plus(cleaned, "")

    def sync_clipboard_now(self, *, reconcile: bool = False) -> None:
        """Ask the clipboard service to sync at once.

        With `reconcile` the round also compares this history with the account's full
        listing, so items deleted on the web (or a web "clear all") leave this device now
        rather than at the next 30-minute check.
        """
        if reconcile and self.paths.clipboard.exists():
            try:
                store = clipstore.Store(self.paths.clipboard)
                try:
                    clipsync.request_reconcile(store)
                finally:
                    store.close()
            except (sqlite3.Error, clipstore.StoreError):
                pass  # Only a shortcut to an earlier check; the regular one still runs.
        d.private_dir(self.paths.runtime)
        d.atomic(self.paths.runtime / clipservice.SYNC_NOW, "1")

    def disconnect_clipboard_plus(self, keep_history: bool = True) -> None:
        """Forget the account. The history here is kept or deleted; the account is untouched."""
        clipboardplus.remove_key(self.paths.config.parent)
        (self.paths.runtime / clipservice.SYNC_NOW).unlink(missing_ok=True)
        if not self.paths.clipboard.exists():
            return
        store = clipstore.Store(self.paths.clipboard)
        try:
            store.reset_sync()  # Whatever account comes next starts from scratch.
            if not keep_history:
                store.wipe()
        finally:
            store.close()

    def clear_clipboard(
        self, store: clipstore.Store, *, everywhere: bool, keep_favorites: bool
    ) -> int:
        """Clear the history on this device, and in the account (so the web) when asked.

        Clearing the account is remembered first, then the local history is cleared, so a
        crash in between can never leave "cleared here, the account never told". The
        clipboard service sends it to the account on its next round (started now) and
        repeats it until the account accepts. `clipboard_clear_progress` tells how far
        that got. Without a linked account only this device is cleared.
        """
        everywhere = everywhere and self.clipboard_plus_linked()
        # The next sync must not bring back what was just cleared (images never sync).
        # Stamped before the clear, so a copy made during it is kept and syncs.
        store.meta_set(clipstore.META_CLEARED, repr(time.time()))
        if everywhere:
            clipsync.request_clear(store, favorites=not keep_favorites)
        count = store.clear(keep_favorites=keep_favorites, tombstones=everywhere)
        if everywhere:
            self.sync_clipboard_now()
        return count

    def clipboard_clear_progress(self, store: clipstore.Store) -> str:
        """Where a clear-everywhere stands.

        "done" (nothing waiting for the account: it is cleared, or no clear was asked),
        "working" (the service is on it), "waiting" (offline or the service is not
        running; it finishes by itself when back online) or "reconnect" (the account
        refused this device's key).
        """
        if not store.meta_get(clipstore.META_CLEAR):
            return "done"
        state = self.clipboard_plus_state()
        if state.kind == "reconnect":
            return "reconnect"
        if state.kind == "connected" and state.sync in ("ok", "syncing"):
            return "working"
        return "waiting"

    def delete_clipboard_data(self) -> None:
        """Erase the clipboard history, images and sync state on this device only.

        The Clipboard+ account is not told: its copy (and the web dashboard) stay.
        """
        store = clipstore.Store(self.paths.clipboard)
        try:
            store.wipe()
        finally:
            store.close()

    def copy_item(self, item: clipstore.Item, store: clipstore.Store) -> None:
        """Put a history item back on the system clipboard."""
        config = d.Config(self.paths)
        try:
            if item.kind == "image":
                path = store.image_path(item)
                if not path.is_file():
                    raise d.DictationError("That image is no longer on this computer.")
                desktop.copy_image(config.values, path)
            else:
                d.copy_text(config, self.paths, item.text)
        except FileNotFoundError as exc:
            # The clipboard tool itself is missing (xclip / wl-copy on Linux).
            log.warning("copy failed, tool missing: %s", exc)
            raise d.DictationError(
                "Couldn’t copy: this computer is missing its clipboard tool. "
                "Re-run the installer to add it."
            ) from exc
        except OSError as exc:
            log.warning("copy failed: %s", exc)
            raise d.DictationError("Couldn’t copy that item. Try again.") from exc

    def open_clipboard_website(self) -> None:
        """The user's history once linked; otherwise the Clipboard+ site."""
        import webbrowser

        webbrowser.open(
            clipboardplus.DASHBOARD_URL if self.clipboard_plus_linked() else clipboardplus.SITE
        )

    def microphones(self) -> list[str]:
        """The microphones to offer (device ids; `microphone_names` has friendly names)."""
        self.microphone_names: dict[str, str] = {}
        config = d.Config(self.paths)
        try:
            result = subprocess.run(
                desktop.recorder_command(config.values, listing=True),
                capture_output=True,
                timeout=15,
                check=False,
                **desktop.process_options(),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise d.DictationError(
                "Couldn’t check microphones. Check the audio tool and microphone permissions, then try again."
            ) from exc
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        backend = desktop.audio_backend(config.values)
        if backend == "alsa" and result.returncode != 0:
            log.warning("microphone discovery failed: %s", permissions.tail_of(result.stderr))
            raise d.DictationError(
                "Microphone discovery failed. "
                + permissions.microphone_message().removeprefix("Microphone could not start. ")
            )
        if backend == "alsa":
            devices = self._alsa_microphones(output)
        elif backend == "dshow":
            devices = re.findall(r'"([^"\n]+)"\s+\(audio\)', output)
        else:
            audio = output.partition("AVFoundation audio devices:")[2]
            devices = re.findall(r"\[\d+\]\s+(.+)", audio)
        if not devices:
            raise d.DictationError(
                "No microphones found. Connect a microphone, then try again. "
                + permissions.microphone_message().removeprefix("Microphone could not start. ")
            )
        return list(dict.fromkeys(devices))

    def _alsa_microphones(self, listing: str) -> list[str]:
        """The inputs worth offering from `arecord -L`, the system default first.

        Outputs, mixers and raw variants (null, dmix, surround, hw…) are left out; each
        sound card is offered once, by the name its description gives it.
        """
        entries: list[tuple[str, str]] = []
        for line in listing.splitlines():
            if line and not line[0].isspace():
                entries.append((line.strip(), ""))
            elif entries and not entries[-1][1] and line.strip():
                entries[-1] = (entries[-1][0], line.strip())
        names = {"default": "System default (recommended)"}
        devices = ["default"] if any(device == "default" for device, _ in entries) else []
        for device, description in entries:
            if device in ("pipewire", "pulse"):
                names[device] = "PipeWire" if device == "pipewire" else "PulseAudio"
                devices.append(device)
            elif device.startswith("plughw:"):
                names[device] = description or device
                devices.append(device)
        if not devices:  # An unusual listing: offer it as it is rather than nothing.
            devices = [device for device, _ in entries if device != "null"]
        self.microphone_names = names
        return devices

    def prepare(
        self,
        language: str,
        device: str,
        model: str,
        progress: Callable[[int, int], None] | None = None,
        remote: Remote | None = None,
        pause: threading.Event | None = None,
    ) -> None:
        if d.busy(self.paths):
            raise d.DictationError("Finish recording before changing setup.")
        if language not in ("en", "auto") or not device.strip():
            raise d.DictationError("Choose a language and microphone first.")
        if desktop.platform_name() == "windows" and device == "default":
            raise d.DictationError("Choose Refresh, then pick the microphone you’ll speak into.")
        candidate = d.Config(self.paths)
        key_file = d.key_file(self.paths)
        settings: dict[str, object]
        new_host = False
        if remote is not None:
            host = urllib.parse.urlsplit(remote.endpoint.strip()).hostname
            loopback = host in ("localhost", "127.0.0.1", "::1")
            # A saved key belongs to the service it was entered for; never send it elsewhere.
            new_host = host != urllib.parse.urlsplit(candidate.s("endpoint")).hostname
            if not remote.key and not loopback and (new_host or not key_file.is_file()):
                raise d.DictationError(
                    f"Enter the API key for {host}. A saved key is only used with its own service."
                    if key_file.is_file()
                    else "Enter the API key for your transcription service."
                )
            # Choosing a service is the explicit consent to send audio to it.
            settings = dict(
                backend="http",
                endpoint=remote.endpoint.strip(),
                api_model=remote.model.strip(),
                allow_remote=not loopback,
            )
        else:
            if not model:
                # Fail with what to do (offline, disk full) before a long download starts.
                onboarding.preflight_download(self.paths.config.parent / "models")
            path = onboarding.validate_model(
                Path(model).expanduser()
                if model
                else onboarding.download_model(
                    self.paths.config.parent / "models", language, progress, pause
                )
            )
            settings = dict(backend="local", model=str(path.resolve()), allow_remote=False)
        candidate.values.update(language=language, device=device.strip(), **settings)
        candidate.check(recording=True)
        d.private_dir(self.paths.config.parent)
        if remote is not None and remote.key:
            d.atomic(key_file, remote.key.strip())  # atomic() creates owner-only files.
        elif remote is None or new_host:
            key_file.unlink(missing_ok=True)
        # Save the user's file settings, not temporary DICTATION_* environment
        # overrides inherited by this desktop process.
        saved = d.DEFAULTS | d.read_json(self.paths.config)
        for key in ("ffmpeg", "whisper_bin"):
            if not saved[key]:
                saved[key] = candidate.values[key]
        saved.update(language=language, device=device.strip(), **settings)
        d.atomic(self.paths.config, json.dumps(saved, indent=2))

    def set_voice(self, language: str, device: str) -> None:
        """Save the language and microphone at once; the next recording uses them."""
        if d.busy(self.paths):
            raise d.DictationError("Finish recording before changing the microphone or language.")
        if language not in ("en", "auto") or not device.strip():
            raise d.DictationError("Choose a language and microphone first.")
        if desktop.platform_name() == "windows" and device == "default":
            raise d.DictationError("Choose Refresh, then pick the microphone you’ll speak into.")
        d.private_dir(self.paths.config.parent)
        saved = d.DEFAULTS | d.read_json(self.paths.config)
        saved.update(language=language, device=device.strip())
        d.atomic(self.paths.config, json.dumps(saved, indent=2))

    def english_only_model(self) -> bool:
        """Whether dictation runs a local English-only model (whisper's `*.en` files)."""
        try:
            config = d.Config(self.paths)
        except (d.DictationError, OSError):
            return False
        return config.s("backend") == "local" and Path(config.s("model")).name.endswith(".en.bin")

    def set_option(self, key: str, value: bool) -> None:
        """Save one on/off dictation option at once (the recording bar, live drafts)."""
        if key not in ("overlay", "live", "auto_paste", "notifications"):
            raise ValueError(key)
        d.private_dir(self.paths.config.parent)
        saved = d.DEFAULTS | d.read_json(self.paths.config)
        saved[key] = value
        d.atomic(self.paths.config, json.dumps(saved, indent=2))

    def set_sounds(self, mode: str) -> None:
        """Save the audible cues setting: off, errors (the default) or all."""
        if mode not in cues.MODES:
            raise ValueError(mode)
        d.private_dir(self.paths.config.parent)
        saved = d.DEFAULTS | d.read_json(self.paths.config)
        saved["sounds"] = mode
        d.atomic(self.paths.config, json.dumps(saved, indent=2))

    def permission_help(self) -> list[tuple[str, str, str]]:
        """What the operating system may still need to be told: (title, why, settings link).

        Empty on Linux, where paste helpers and the microphone need no settings page.
        """
        found: list[tuple[str, str, str]] = []
        if desktop.platform_name() == "macos":
            if permissions.accessibility_trusted() is False:
                found.append(
                    (
                        "Allow Accessibility",
                        permissions.accessibility_explanation(),
                        permissions.ACCESSIBILITY_URL,
                    )
                )
            if permissions.microphone_status() in ("denied", "not_determined"):
                found.append(
                    (
                        "Allow the microphone",
                        permissions.microphone_message("macos"),
                        permissions.MAC_MICROPHONE_URL,
                    )
                )
        return found

    def action(self, action: str, *, expected_draft: str | None = None) -> None:
        config = d.Config(self.paths)
        if action == "copy":
            d.copy_text(config, self.paths)
        elif action == "copy-concise":
            import rewriting

            rewriting.run(config, self.paths, "copy", expected_draft=expected_draft)
        else:
            d.dispatch(config, self.paths, action)

    def concise(self) -> str:
        """Generate a reviewable draft while retaining the original transcript."""
        import rewriting

        rewriting.run(d.Config(self.paths), self.paths, "concise")
        return str(d.read_json(self.paths.cache / "concise.json").get("text", ""))
