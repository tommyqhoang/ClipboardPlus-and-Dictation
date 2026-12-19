"""Tray behavior with a stand-in for pystray; no desktop session needed."""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import clipcontrol
import clipstore
import dictation as d
import hotkeys
import support
import tray


class Item:
    def __init__(self, text, action, **options):
        self.text, self.action, self.options = text, action, options


class Menu(tuple):
    SEPARATOR = "separator"

    def __new__(cls, *items):
        return super().__new__(cls, items)


class Icon:
    def __init__(self, name, icon, title, menu):
        self.icon, self.title, self.menu = icon, title, menu
        self.updates = 0
        self.notifications = []
        self.notification_titles = []
        self.stopped = False

    def update_menu(self):
        self.updates += 1

    def notify(self, message, title):
        self.notifications.append(message)
        self.notification_titles.append(title)

    def stop(self):
        self.stopped = True


class LinuxIcon(Icon):
    """pystray's GTK/AppIndicator icon: every change writes a new temp file."""

    def __init__(self, *args):
        self.removed = 0
        self._icon_path = None
        super().__init__(*args)

    def _update_fs_icon(self):
        self._icon_path = "/tmp/temporary"

    def _remove_fs_icon(self):
        self.removed += 1

    @property
    def icon(self):
        return self._icon

    @icon.setter
    def icon(self, value):
        self._icon = value
        self._remove_fs_icon()
        self._update_fs_icon()


class Picture:
    def __init__(self, name):
        self.name = name

    def save(self, path, kind):
        Path(path).write_text(f"{kind}:{self.name}")


class FakeHotKey:
    def __init__(self, *_):
        self.registered = []
        self.refuse = set()

    def register(self, shortcut):
        self.registered.append(shortcut)
        return shortcut not in self.refuse


ITEM = clipstore.Item(
    id=1,
    kind="text",
    text="",
    image_file="",
    thumb_file="",
    width=0,
    height=0,
    bytes=0,
    created_at=0.0,
    updated_at=0.0,
    favorite=False,
    label="",
    source="desktop",
    cloud_id="",
    cloud_key="",
    cloud_favorite=False,
    dirty=False,
    sync_skip=False,
)


class TrayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.addCleanup(support.release_logs, folder)
        environment = patch.dict(
            os.environ,
            {
                "XDG_CONFIG_HOME": str(folder / "config"),
                "XDG_CACHE_HOME": str(folder / "cache"),
                "XDG_RUNTIME_DIR": str(folder / "runtime"),
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        self.paths = d.Paths()
        d.private_dir(self.paths.runtime)
        pystray = SimpleNamespace(MenuItem=Item, Menu=Menu, Icon=Icon)
        image = SimpleNamespace(open=lambda path: Path(path).name)
        self.tray = tray.Tray(pystray, image)
        self.addCleanup(self.tray.quit)
        # Menu tests control update results explicitly. A live background check
        # can update the menu or write into this test's temp dir during cleanup.
        self.real_start_update_check = self.tray.start_update_check
        self.tray.start_update_check = Mock()
        self.tray.hotkey = FakeHotKey()
        self.tray.history_key = FakeHotKey()
        popen = patch.object(tray.subprocess, "Popen")
        self.popen = popen.start()
        self.addCleanup(popen.stop)
        # Popen is patched process-wide, so the `icacls` call that locks down a new
        # folder on Windows would get a mock; that lock-down is tested in test_desktop.
        restrict = patch.object(d.desktop, "restrict_to_owner", return_value=True)
        restrict.start()
        self.addCleanup(restrict.stop)
        # ClipboardControl captures Popen as a default argument when imported,
        # before the patch above. Replace that bound value too or tests launch a
        # real clipboard service that writes into the temporary directory.
        self.tray.clip._popen = self.popen

    def items(self, menu=None):
        for entry in menu if menu is not None else self.tray.icon.menu:
            if isinstance(entry, Item):
                yield entry
                if isinstance(entry.action, Menu):
                    yield from self.items(entry.action)

    def item(self, text):
        for entry in self.items():
            label = entry.text(None) if callable(entry.text) else entry.text
            if label.startswith(text):
                return entry
        raise AssertionError(text)

    def test_linux_tray_icons_are_steady_files_that_are_never_deleted(self):
        # GNOME's top bar sometimes read pystray's deleted temp file and showed nothing.
        pystray = SimpleNamespace(MenuItem=Item, Menu=Menu, Icon=LinuxIcon)
        linux = tray.Tray(pystray, SimpleNamespace(open=lambda path: Picture(Path(path).name)))
        icon = linux.icon
        idle = str(self.paths.runtime / "tray-idle.png")
        recording = str(self.paths.runtime / "tray-recording.png")
        self.assertEqual(icon._icon_path, idle)
        self.assertEqual(Path(recording).read_text(), "PNG:tray-recording.png")
        removed = icon.removed
        icon.icon = linux.images["recording"]
        self.assertEqual(icon._icon_path, recording)
        icon.icon = linux.images["idle"]
        self.assertEqual(icon._icon_path, idle)
        self.assertEqual(icon.removed, removed)  # Nothing is deleted any more.
        self.assertTrue(Path(idle).exists() and Path(recording).exists())

    def test_menu_matches_macos_and_uses_shared_icon(self):
        labels = [
            entry.text if isinstance(entry.text, str) else "dynamic" for entry in self.items()
        ]
        for expected in (
            "Cancel Recording",
            "Copy Last Transcript",
            "Record New Shortcut…",
            "Open at Login",
            "Clipboard+ Website…",
            "Settings…",
            f"Quit {hotkeys.APP_NAME}",
        ):
            self.assertIn(expected, labels)
        top = [entry.text for entry in self.tray.icon.menu if isinstance(entry, Item)]
        for tucked in ("Open at Login", "Clipboard+ Website…"):
            self.assertNotIn(tucked, top)  # Under More, keeping the menu short.
        self.assertEqual(self.tray.icon.icon, "whisper-dictation.png")
        with patch("webbrowser.open") as browser:
            self.item("Clipboard+ Website").action()
        browser.assert_called_once_with(hotkeys.CLIPBOARD_PLUS)

    def test_shortcut_runs_engine_or_opens_setup(self):
        with patch.object(self.tray.service, "ready", return_value=False):
            self.item("Start Dictation").action()
        self.assertIn("--setup", self.popen.call_args.args[0])
        with patch.object(self.tray.service, "ready", return_value=True):
            self.tray.pressed()
        self.assertTrue(self.popen.call_args.args[0][-1].endswith("dictation.py"))
        self.item("Cancel Recording").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--cancel")
        self.item("Copy Last Transcript").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--copy-last")
        self.item("Record New Shortcut").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--shortcut")
        self.item("Settings").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--settings")

    def test_primary_click_opens_history_or_the_window_without_recording(self):
        # pystray chooses the first default from ALL items, including hidden
        # ones. Visibility alone cannot change the primary-click action.
        def primary_click():
            for entry in self.items():
                default = entry.options.get("default", False)
                if default(None) if callable(default) else default:
                    entry.action()
                    return
            self.fail("No primary-click action")

        for dictation, clipboard in ((True, True), (False, True), (True, False), (False, False)):
            with self.subTest(dictation=dictation, clipboard=clipboard):
                self.tray.preferences.save(features=hotkeys.Features(dictation, clipboard))
                with (
                    patch.object(self.tray, "open_window") as opened,
                    patch.object(self.tray, "run_engine") as engine,
                ):
                    primary_click()
                opened.assert_called_once_with("--clipboard" if clipboard else "")
                engine.assert_not_called()

    def test_start_action_is_disabled_during_transcription(self):
        action = self.item("Start Dictation")
        for phase, enabled in (("idle", True), ("recording", True), ("transcribing", False)):
            self.tray.phase = phase
            self.assertEqual(action.options["enabled"](None), enabled)

    def test_negative_history_index_does_not_copy_the_last_item(self):
        self.tray.preferences.save(features=hotkeys.Features(True, True))
        self.tray.rows = [ITEM]
        self.tray.store = Mock()
        with patch.object(self.tray.service, "copy_item") as copy:
            self.tray.copy_row(-1)
        copy.assert_not_called()

    def test_unexpected_history_copy_error_is_reported_without_escaping(self):
        self.tray.preferences.save(features=hotkeys.Features(True, True))
        self.tray.rows = [ITEM]
        self.tray.store = Mock()
        with (
            patch.object(self.tray.service, "copy_item", side_effect=TypeError("private value")),
            patch.object(tray.telemetry, "capture") as capture,
            patch.object(self.tray, "notify") as notify,
        ):
            self.tray.copy_row(0)
        capture.assert_called_once()
        self.assertEqual(capture.call_args.kwargs, {"stage": "clipboard_copy"})
        notify.assert_called_once_with("Couldn’t copy that item. Try again.")

    @unittest.skipUnless(importlib.util.find_spec("pystray"), "pystray is not installed")
    def test_recent_rows_accept_real_pystray_callback_arguments(self):
        # Use the actual callback adapter, with no display or system tray.
        with patch.dict(sys.modules), patch.dict(os.environ, {"PYSTRAY_BACKEND": "dummy"}):
            import pystray

            self.tray.preferences.save(features=hotkeys.Features(True, True))
            self.tray.rows = [ITEM, dataclasses.replace(ITEM, id=2)]
            self.tray.store = Mock()
            with patch.object(self.tray.service, "copy_item") as copy:
                for index in range(2):
                    descriptor = self.tray.icon.menu[index + 2]
                    entry = pystray.MenuItem("Recent", descriptor.action)
                    entry(self.tray.icon)
                    self.assertEqual(copy.call_args.args[0].id, index + 1)

    def test_windows_callback_failure_does_not_stop_the_hotkey_loop(self):
        key = tray.WindowsHotKey.__new__(tray.WindowsHotKey)
        key.user32, key.kernel32 = Mock(), Mock()
        key.ready = threading.Event()
        key.callback = Mock(side_effect=[OSError("window could not open"), None])
        events = iter((tray.WM_HOTKEY, tray.WM_HOTKEY, 0))

        def message(target, *_args):
            event = next(events)
            target._obj.message = event
            return int(bool(event))

        key.user32.GetMessageW.side_effect = message
        with patch.object(tray, "log") as log, patch.object(tray.telemetry, "capture"):
            key.loop()
        self.assertEqual(key.callback.call_count, 2)
        log.exception.assert_called_once()

    def test_run_engine_uses_a_sibling_binary_when_frozen(self):
        with patch.object(tray.desktop, "relaunch", return_value=["/opt/Clipboard+/dictation"]):
            self.tray.run_engine()
        self.assertEqual(self.popen.call_args.args[0], ["/opt/Clipboard+/dictation"])

    def test_sync_login_uses_persistent_relaunch_for_the_tray_entry(self):
        # Persisted as an autostart entry / registry Run value — must stay
        # runnable after an AppImage's mount point disappears, unlike a
        # same-session relaunch().
        with (
            patch.object(
                tray.desktop, "persistent_relaunch", return_value=["/opt/Clipboard+/tray"]
            ) as persistent_relaunch,
            patch.object(tray.hotkeys, "set_login_item") as set_login_item,
        ):
            self.tray.sync_login()
        persistent_relaunch.assert_called_once_with("tray")
        set_login_item.assert_called_once_with(
            self.tray.preferences.open_at_login(), ["/opt/Clipboard+/tray"]
        )

    def test_open_app_window_uses_a_sibling_binary_when_frozen(self):
        with patch.object(tray.desktop, "relaunch", return_value=["/opt/Clipboard+/app"]):
            tray.open_app_window("--clipboard")
        self.assertEqual(self.popen.call_args.args[0], ["/opt/Clipboard+/app"])

    def test_a_window_that_cannot_start_is_reported_not_ignored(self):
        self.popen.side_effect = OSError("missing binary")
        with patch.object(self.tray, "notify") as notify:
            self.tray.open_window("--clipboard")
        notify.assert_called_once_with(tray.OPEN_FAILED)
        self.popen.side_effect = None

    def test_presets_and_taken_shortcuts(self):
        preset = hotkeys.PRESETS[1]
        self.item(preset.label()).action()
        self.assertEqual(self.tray.shortcut, preset)
        self.assertEqual(hotkeys.Preferences(self.paths).shortcut(), preset)
        self.assertTrue(self.item(preset.label()).options["checked"](None))
        taken = hotkeys.PRESETS[2]
        self.tray.hotkey.refuse.add(taken)
        with patch.object(tray.desktop, "platform_name", return_value="windows"):
            self.tray.apply(taken)
        self.assertEqual(self.tray.shortcut, preset)
        self.assertIn("already in use", self.tray.icon.notifications[-1])

    def test_tick_tracks_recording_and_shortcut_window(self):
        with patch.object(self.tray.service, "ready", return_value=True):
            self.tray.hotkey_ok = True
            self.tray.tick()
            self.assertIn("anywhere to dictate", self.tray.status_text())
            self.assertIn("Start Dictation", self.tray.toggle_text())
            self.assertFalse(self.visible("Cancel Recording"))
            d.atomic(self.paths.state, '{"phase":"recording","started_at":0}')
            with patch.object(d, "busy", return_value=True):
                self.tray.tick()
            self.assertEqual(self.tray.icon.icon, "tray-recording.png")
            self.assertIn("recording", self.tray.icon.title)
            self.assertEqual(self.tray.status_text(), "Recording…")
            self.assertIn("Stop and Transcribe", self.tray.toggle_text())
            self.assertTrue(self.visible("Cancel Recording"))
            d.atomic(self.paths.state, '{"phase":"transcribing"}')
            with patch.object(d, "busy", return_value=True):
                self.tray.tick()
            self.assertEqual(self.tray.status_text(), "Transcribing…")
            self.assertEqual(self.tray.toggle_text(), "Transcribing…")
            self.tray.hotkey_ok = False
            d.atomic(self.paths.state, '{"phase":"idle"}')
            self.tray.tick()
            self.assertIn("keyboard settings", self.tray.status_text())
        with patch.object(self.tray.service, "ready", return_value=False):
            self.assertIn("Finish setup", self.tray.status_text())
        # The shortcut window pauses the old shortcut, then applies the new one.
        window = tray.desktop.lock(self.paths.runtime / "app.lock")  # The window is open.
        self.addCleanup(os.close, window)
        capture = self.paths.runtime / "shortcut-capture"
        capture.write_text("capturing")
        self.tray.tick()
        self.assertIsNone(self.tray.hotkey.registered[-1])
        capture.unlink()
        self.tray.tick()
        self.assertEqual(self.tray.hotkey.registered[-1], self.tray.shortcut)
        capture.write_text("capturing")
        self.tray.tick()
        hotkeys.Preferences(self.paths).save(shortcut=hotkeys.PRESETS[3])
        capture.unlink()
        self.tray.tick()
        self.assertEqual(self.tray.shortcut, hotkeys.PRESETS[3])
        with patch.object(tray.workflow, "snapshot", side_effect=OSError):
            self.tray.tick()
        (self.paths.runtime / "menubar-quit").write_text("quit")
        self.tray.tick()
        self.assertTrue(self.tray.icon.stopped)

    def test_restore_request_reregisters_the_visible_tray_icon(self):
        self.tray.icon.visible = True
        self.tray.icon.icon = "missing"
        (self.paths.runtime / tray.STATUS_ITEM_RESTORE).write_text("restore")
        self.tray.tick()
        self.assertFalse((self.paths.runtime / tray.STATUS_ITEM_RESTORE).exists())
        self.assertTrue(self.tray.icon.visible)
        self.assertEqual(self.tray.icon.icon, "whisper-dictation.png")
        self.assertGreater(self.tray.icon.updates, 0)

    def test_login_item_and_startup(self):
        with patch.object(hotkeys, "set_login_item") as login:
            self.item("Open at Login").action()
            login.assert_called_once()
            self.assertFalse(login.call_args.args[0])
            self.assertTrue(login.call_args.args[1][-1].endswith("tray.py"))
        self.assertFalse(self.item("Open at Login").options["checked"](None))
        icon = Mock()
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),
            patch.object(tray, "GnomeHotKey", FakeHotKey),
            patch.object(hotkeys, "set_login_item"),
            patch.object(self.tray, "tick", side_effect=lambda: self.tray.quit()),
        ):
            self.tray.started(icon)
        self.assertTrue(icon.visible)
        self.assertTrue(self.tray.hotkey_ok)
        self.assertIn("--setup", self.popen.call_args.args[0])
        self.tray.icon.notify = Mock(side_effect=NotImplementedError)
        with patch.object(tray.d, "notify") as notify:
            self.tray.notify("shown by the desktop notifier when pystray cannot")
        notify.assert_called_once_with(None, "shown by the desktop notifier when pystray cannot")

    def test_the_history_shortcut_is_registered_while_clipboard_is_on(self):
        hotkeys.Preferences(self.paths).save(features=hotkeys.Features(True, True))
        self.tray.sync_history_shortcut()
        self.assertEqual(self.tray.history_key.registered, [hotkeys.DEFAULT_HISTORY])
        self.tray.sync_history_shortcut()  # Unchanged: not registered again.
        self.assertEqual(len(self.tray.history_key.registered), 1)
        self.assertIn(hotkeys.DEFAULT_HISTORY.label(), self.tray.history_text())
        hotkeys.Preferences(self.paths).save(features=hotkeys.Features(True, False))
        self.tray.clip._stamp = None
        self.tray.sync_history_shortcut()
        self.assertEqual(self.tray.history_key.registered[-1], None)
        self.tray.open_history()
        self.popen.assert_not_called()

    def test_gnome_hotkey_binds_toggle_command(self):
        taken = hotkeys.Conflict("Old dictation", hotkeys.GNOME_LIST_PREFIX + "custom0/")
        with (
            patch.object(hotkeys, "detect_backend", return_value="gnome"),
            patch.object(hotkeys, "gnome_shortcut", return_value=True) as bind,
            patch.object(hotkeys, "gnome_conflict", return_value=taken),
        ):
            gnome = tray.GnomeHotKey(lambda: None)
            self.assertTrue(gnome.register(hotkeys.DEFAULT))
            self.assertEqual(gnome.conflict, taken)
            self.assertTrue(gnome.register(None))
            self.assertIsNone(gnome.conflict)
        # The desktop runs the command with the marker that lets the press be acknowledged
        # (register_shortcut adds it; the tray's own command stays the bare launcher).
        self.assertEqual(Path(bind.call_args.args[1][0]).name, "dictate-toggle")
        self.assertEqual(bind.call_args.args[1][-1], "--via-shortcut")

    def test_gnome_hotkey_defaults_to_persistent_relaunch_when_frozen(self):
        # bin/dictate-toggle only exists for a source install; a packaged build
        # (including an AppImage, where the default must survive its mount
        # point disappearing) has no such script.
        with (
            patch.object(tray.desktop, "frozen_root", return_value=Path("/opt/Clipboard+")),
            patch.object(
                tray.desktop, "persistent_relaunch", return_value=["/opt/Clipboard+/dictation"]
            ) as persistent_relaunch,
        ):
            gnome = tray.GnomeHotKey(lambda: None)
        persistent_relaunch.assert_called_once_with("dictation")
        self.assertEqual(gnome.command, ["/opt/Clipboard+/dictation"])

    def test_a_conflict_is_recorded_and_announced_once(self):
        taken = hotkeys.Conflict("Old dictation", hotkeys.GNOME_LIST_PREFIX + "custom0/")
        self.tray.hotkey.conflict = taken
        self.tray.hotkey_ok = True
        self.tray.record_dictation()
        self.tray.record_dictation()
        self.assertEqual(hotkeys.shortcut_conflict(self.paths), taken)
        told = [n for n in self.tray.icon.notifications if "Old dictation" in n]
        self.assertEqual(len(told), 1)

    def test_main_refuses_macos(self):
        with patch.object(tray.desktop, "platform_name", return_value="macos"):
            self.assertEqual(tray.main(), 1)

    def test_reopening_an_existing_tray_requests_icon_restore_and_opens_window(self):
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),
            patch.object(tray.d, "Paths", return_value=self.paths),
            patch.object(tray.desktop, "lock", return_value=None),
            patch.object(tray, "open_app_window") as open_window,
        ):
            self.assertEqual(tray.main(), 0)
        self.assertEqual((self.paths.runtime / tray.STATUS_ITEM_RESTORE).read_text(), "restore")
        open_window.assert_called_once_with()

    def test_main_without_a_display_exits_quietly_instead_of_crashing(self):
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),
            patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}),
            patch.object(tray.telemetry, "capture") as capture,
        ):
            self.assertEqual(tray.main(), 1)
        capture.assert_not_called()
        # The lock is released: a later start (at login) is not blocked.
        again = tray.desktop.lock(self.paths.runtime / "menubar.lock")
        self.assertIsNotNone(again)
        os.close(again)

    def test_main_with_an_unreachable_display_exits_quietly_but_real_errors_surface(self):
        real_import = __import__

        def importing(error):
            def fake(name, *args, **kwargs):
                if name == "pystray":
                    raise error
                return real_import(name, *args, **kwargs)

            return fake

        unreachable = type("DisplayConnectionError", (Exception,), {})("no X server")
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),  # macOS: menubar.py.
            patch.object(tray.desktop, "has_display", return_value=True),
            patch.object(tray.telemetry, "install"),
            patch.object(sys, "argv", [sys.argv[0], tray.SUPERVISED_CHILD]),
            patch("builtins.__import__", importing(unreachable)),
        ):
            self.assertEqual(tray.main(), 1)
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),  # macOS: menubar.py.
            patch.object(tray.desktop, "has_display", return_value=True),
            patch.object(tray.telemetry, "install"),
            patch.object(sys, "argv", [sys.argv[0], tray.SUPERVISED_CHILD]),
            patch("builtins.__import__", importing(ImportError("pystray missing"))),
            self.assertRaises(ImportError),
        ):
            tray.main()
        again = tray.desktop.lock(self.paths.runtime / "menubar.lock")
        self.assertIsNotNone(again)  # Released either way.
        os.close(again)

    def test_main_runs_the_tray_icon(self):
        fake = MagicMock()
        (self.paths.runtime / "menubar-quit").write_text("quit")  # Left by the last quit.
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),  # macOS: menubar.py.
            patch.object(tray.desktop, "has_display", return_value=True),
            patch.object(tray.telemetry, "install") as install,
            patch.object(sys, "argv", [sys.argv[0], tray.SUPERVISED_CHILD]),
            patch.object(tray, "tray_available", return_value=True),
            # Neither is installed where only the standard library is (Python 3.10/3.14 CI).
            patch.dict(sys.modules, {"pystray": fake, "PIL": MagicMock()}),
            patch.object(tray, "Tray") as made,
        ):
            made.return_value.quit_requested = True
            self.assertEqual(tray.main(), 0)
        install.assert_called_once_with("tray")
        made.assert_called_once()
        made.return_value.icon.run.assert_called_once_with(setup=made.return_value.started)
        self.assertFalse((self.paths.runtime / "menubar-quit").exists())

    def desktop_answering(self, desktop_name, owned, which="/usr/bin/gdbus"):
        answer = SimpleNamespace(returncode=0, stdout=f"({owned},)\n")
        return (
            patch.object(tray.desktop, "platform_name", return_value="linux"),
            patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": desktop_name}),
            patch.object(tray.shutil, "which", return_value=which),
            patch.object(tray.subprocess, "run", return_value=answer),
        )

    def test_gnome_without_appindicator_has_no_tray(self):
        patches = self.desktop_answering("ubuntu:GNOME", "false")
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertFalse(tray.tray_available())

    def test_gnome_with_appindicator_and_other_desktops_have_a_tray(self):
        patches = self.desktop_answering("ubuntu:GNOME", "true")
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertTrue(tray.tray_available())
        patches = self.desktop_answering("KDE", "false")
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertTrue(tray.tray_available())
        patches = self.desktop_answering("GNOME", "false", which=None)  # Can't ask: assume yes.
        with patches[0], patches[1], patches[2], patches[3]:
            self.assertTrue(tray.tray_available())
        with patch.object(tray.desktop, "platform_name", return_value="windows"):
            self.assertTrue(tray.tray_available())

    def test_a_failing_bus_query_assumes_a_tray(self):
        patches = self.desktop_answering("GNOME", "false")
        with (
            patches[0],
            patches[1],
            patches[2],
            patch.object(tray.subprocess, "run", side_effect=OSError),
        ):
            self.assertTrue(tray.tray_available())

    def test_missing_tray_is_explained_and_the_window_opens_once(self):
        with (
            patch.object(tray.d, "notify") as notify,
            patch.object(tray, "open_app_window") as window,
            patch("sys.stderr"),
        ):
            tray.announce_missing_tray(self.paths)
            tray.announce_missing_tray(self.paths)
        self.assertEqual(notify.call_count, 1)
        self.assertIn("appindicatorsupport@rgcjonas.gmail.com", notify.call_args.args[1])
        window.assert_called_once_with()

    def test_main_tells_the_user_when_there_is_no_tray_and_still_runs(self):
        fake = MagicMock()
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),
            patch.object(tray.desktop, "has_display", return_value=True),
            patch.object(tray.telemetry, "install"),
            patch.object(sys, "argv", [sys.argv[0], tray.SUPERVISED_CHILD]),
            patch.object(tray, "tray_available", return_value=False),
            patch.object(tray, "announce_missing_tray") as announce,
            patch.dict(sys.modules, {"pystray": fake, "PIL": MagicMock()}),
            patch.object(tray, "Tray") as made,
        ):
            made.return_value.quit_requested = True
            self.assertEqual(tray.main(), 0)
        announce.assert_called_once()
        made.return_value.icon.run.assert_called_once()

    def test_main_reports_an_unrequested_backend_exit_as_a_failure(self):
        fake = MagicMock()
        with (
            patch.object(tray.desktop, "platform_name", return_value="linux"),
            patch.object(tray.desktop, "has_display", return_value=True),
            patch.object(tray.telemetry, "install"),
            patch.object(tray, "tray_available", return_value=True),
            patch.object(sys, "argv", [sys.argv[0], tray.SUPERVISED_CHILD]),
            patch.dict(sys.modules, {"pystray": fake, "PIL": MagicMock()}),
            patch.object(tray, "Tray") as made,
        ):
            made.return_value.quit_requested = False
            self.assertEqual(tray.main(), 1)

    def test_supervisor_restarts_a_failed_tray_and_stops_after_clean_quit(self):
        failed, clean = Mock(), Mock()
        failed.wait.return_value = 1
        clean.wait.return_value = 0
        start = Mock(side_effect=(failed, clean))
        delays = []
        result = tray.supervise(["tray"], popen=start, sleep=delays.append)
        self.assertEqual(result, 0)
        self.assertEqual(start.call_count, 2)
        self.assertEqual(delays, [tray.RESTART_SECONDS])
        self.assertEqual(start.call_args.args[0], ["tray", tray.SUPERVISED_CHILD])
        self.assertEqual(start.call_args.kwargs["stdin"], tray.subprocess.DEVNULL)

    def use_features(self, dictation, clipboard):
        hotkeys.Preferences(self.paths).save(features=hotkeys.Features(dictation, clipboard))
        stamp = self.tray.preferences.path.stat().st_mtime
        os.utime(self.tray.preferences.path, (stamp + 5, stamp + 5))

    def visible(self, text):
        """Whether any menu entry with this label is shown (some labels have two variants)."""
        entries = [
            entry
            for entry in self.items()
            if isinstance(entry.text, str)
            and entry.text.startswith(text)
            or callable(entry.text)
            and entry.text(None).startswith(text)
        ]
        return any(entry.options.get("visible", lambda _: True)(None) for entry in entries)

    def test_menu_shows_only_the_chosen_features(self):
        dictation_items = ("Start Dictation", "Copy Last Transcript", "Shortcut:")
        clipboard_items = (
            "Clipboard History…",
            "Clear Clipboard History…",
            "Pause Clipboard Capture",
        )
        self.use_features(True, False)
        self.assertTrue(all(self.visible(t) for t in dictation_items))
        self.assertFalse(any(self.visible(t) for t in clipboard_items))
        self.use_features(False, True)
        self.assertFalse(any(self.visible(t) for t in dictation_items))
        self.assertTrue(all(self.visible(t) for t in clipboard_items))
        self.use_features(True, True)
        self.assertTrue(all(self.visible(t) for t in dictation_items + clipboard_items))

    def test_pause_and_resume_from_the_menu(self):
        self.use_features(False, True)
        pause = self.item("Pause Clipboard Capture")
        self.assertFalse(self.visible("Resume Clipboard Capture"))
        one_hour, until_resumed = [entry for entry in pause.action]
        self.tray.clip._wall = lambda: 1000.0
        one_hour.action()
        self.assertEqual(self.tray.preferences.clipboard().paused_until, 4600.0)
        self.assertFalse(self.visible("Pause Clipboard Capture"))
        self.assertTrue(self.visible("Resume Clipboard Capture"))
        self.item("Resume Clipboard Capture").action()
        self.assertEqual(self.tray.preferences.clipboard().paused_until, 0.0)
        until_resumed.action()
        self.assertEqual(self.tray.preferences.clipboard().paused_until, -1)

    def test_clipboard_history_opens_the_window_on_that_page(self):
        self.use_features(False, True)
        self.item("Clipboard History…").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--clipboard")
        self.assertTrue(self.popen.call_args.args[0][-2].endswith("app.py"))
        self.item("Clear Clipboard History…").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--clipboard-clear")

    def test_clipboard_menu_actions_ignore_a_recently_disabled_feature(self):
        self.use_features(False, True)
        self.tray.rows = [ITEM]
        recent_item = self.tray.icon.menu[2]
        self.assertTrue(recent_item.options["visible"](None))
        self.use_features(False, False)
        self.assertFalse(self.visible("Search Clipboard History…"))
        self.assertFalse(self.visible("Clear Clipboard History…"))
        self.assertFalse(recent_item.options["visible"](None))
        self.tray.open_history()
        self.tray.open_clear_history()
        self.popen.assert_not_called()
        self.tray.store = Mock()
        with patch.object(self.tray.service, "copy_item") as copy:
            self.tray.copy_row(0)
        copy.assert_not_called()

    def test_tick_keeps_the_clipboard_service_running(self):
        self.use_features(True, True)
        started = Mock()
        started.poll.return_value = None
        self.tray.clip._popen = Mock(return_value=started)
        with patch.object(self.tray.service, "ready", return_value=True):
            for _ in range(3):
                self.tray.tick()
        self.assertEqual(self.tray.clip._popen.call_count, 1)
        self.assertTrue(self.tray.clip._popen.call_args.args[0][1].endswith("clipservice.py"))

    def test_quitting_the_tray_asks_its_clipboard_service_to_quit(self):
        self.use_features(True, True)
        started = Mock()
        started.poll.return_value = None
        self.tray.clip._popen = Mock(return_value=started)
        self.tray.clip.supervise()
        self.tray.quit()
        self.assertTrue((self.paths.runtime / "clip-quit").exists())

    def test_the_dictation_shortcut_follows_the_chosen_features(self):
        self.tray.hotkey_ok = True
        self.tray.dictation_registered = True
        self.use_features(False, True)
        self.tray.sync_dictation_shortcut()
        self.assertIsNone(self.tray.hotkey.registered[-1])
        self.assertFalse(self.tray.dictation_registered)
        self.tray.sync_dictation_shortcut()  # Idempotent.
        self.assertEqual(len(self.tray.hotkey.registered), 1)
        self.use_features(True, True)
        self.tray.sync_dictation_shortcut()
        self.assertEqual(self.tray.hotkey.registered[-1], self.tray.shortcut)
        self.assertTrue(self.tray.dictation_registered)

    def test_preference_changes_are_seen_even_at_the_same_mtime(self):
        # Coarse filesystem clocks (some Windows setups) give two quick saves one
        # mtime; the stamp must also cover the file's size or the tray keeps old
        # settings.
        self.use_features(False, True)
        self.tray.sync_dictation_shortcut()
        stamp = self.tray.preferences.path.stat().st_mtime
        self.use_features(True, True)
        os.utime(self.tray.preferences.path, (stamp, stamp))
        self.tray.sync_dictation_shortcut()
        self.assertEqual(self.tray.hotkey.registered[-1], self.tray.shortcut)

    def test_status_shows_the_clipboard_when_dictation_is_off(self):
        self.use_features(False, True)
        with patch.object(self.tray.clip, "status_line", return_value="Clipboard: 3 items"):
            self.assertEqual(self.tray.status_text(), "Clipboard: 3 items")

    def test_the_menu_is_rebuilt_only_when_something_changed(self):
        self.use_features(True, True)
        self.tray.clip._popen = Mock(return_value=Mock(poll=Mock(return_value=None)))
        # A background update result may arrive between ticks; keep this test
        # focused on an otherwise unchanged menu.
        with (
            patch.object(self.tray.service, "ready", return_value=True),
            patch.object(self.tray, "start_update_check"),
            patch.object(self.tray, "collect_update"),
        ):
            self.tray.tick()
            baseline = self.tray.icon.updates
            for _ in range(5):
                self.tray.tick()
            self.assertEqual(self.tray.icon.updates, baseline)
            self.tray.clip.pause(3600)
            self.tray.tick()
        self.assertEqual(self.tray.icon.updates, baseline + 1)

    def test_changing_another_preference_does_not_reregister_the_shortcut(self):
        self.tray.hotkey_ok = True
        with patch.object(self.tray.service, "ready", return_value=True):
            self.tray.tick()
            before = len(self.tray.hotkey.registered)
            self.tray.preferences.save(open_at_login=False)
            os.utime(self.tray.preferences.path, (10**9, 10**9 + 5))
            self.tray.tick()
        self.assertEqual(len(self.tray.hotkey.registered), before)

    def test_the_tray_is_named_after_the_app(self):
        self.assertEqual(self.tray.icon.title, hotkeys.APP_NAME)
        self.tray.notify("Hello")
        self.assertEqual(self.tray.icon.notification_titles[-1], hotkeys.APP_NAME)
        with (
            patch.object(self.tray.service, "ready", return_value=True),
            patch.object(
                tray.workflow,
                "snapshot",
                return_value={"phase": "recording", "active": True, "elapsed_seconds": 1},
            ),
        ):
            self.tray.tick()
        self.assertTrue(self.tray.icon.title.startswith(hotkeys.APP_NAME))

    def test_recording_does_not_redraw_the_icon_or_menu_every_second(self):
        # AppIndicator rewrites the icon file and builds a new GTK menu on each update,
        # which flickers the top bar and closes an open menu.
        def recording(seconds):
            return {"phase": "recording", "active": True, "elapsed_seconds": seconds}

        with (
            patch.object(self.tray.service, "ready", return_value=True),
            patch.object(tray.desktop, "platform_name", return_value="linux"),
        ):
            self.tray.hotkey_ok = True
            with patch.object(tray.workflow, "snapshot", return_value=recording(1)):
                self.tray.tick()
            updates = self.tray.icon.updates
            for seconds in range(2, 8):
                with patch.object(tray.workflow, "snapshot", return_value=recording(seconds)):
                    self.tray.tick()
            self.assertEqual(self.tray.icon.updates, updates)

    def test_capture_left_by_a_closed_window_does_not_disable_the_shortcut(self):
        (self.paths.runtime / "shortcut-capture").write_text("capturing")
        self.tray.tick()  # No window holds app.lock: the flag is stale.
        self.assertFalse((self.paths.runtime / "shortcut-capture").exists())
        self.assertNotIn(None, self.tray.hotkey.registered)

    def test_the_history_recorder_pauses_both_shortcuts_and_applies_its_choice(self):
        hotkeys.Preferences(self.paths).save(features=hotkeys.Features(True, True))
        self.tray.tick()
        window = tray.desktop.lock(self.paths.runtime / "app.lock")  # The window is open.
        self.addCleanup(os.close, window)
        capture = self.paths.runtime / "history-shortcut-capture"
        capture.write_text("capturing")
        self.tray.tick()
        self.assertIsNone(self.tray.hotkey.registered[-1])
        self.assertIsNone(self.tray.history_key.registered[-1])
        chosen = hotkeys.Shortcut(("ctrl", "alt"), "K")
        hotkeys.Preferences(self.paths).save(history_shortcut=chosen)
        self.tray.tick()  # Still recording: nothing registers behind the recorder's back.
        self.assertIsNone(self.tray.history_key.registered[-1])
        capture.unlink()
        self.tray.tick()
        self.assertEqual(self.tray.hotkey.registered[-1], self.tray.shortcut)
        self.assertEqual(self.tray.history_key.registered[-1], chosen)
        status = hotkeys.shortcut_working(self.paths, hotkeys.HISTORY_STATUS)
        self.assertTrue(status)

    def test_history_recording_closed_without_a_choice_registers_the_old_one_again(self):
        hotkeys.Preferences(self.paths).save(features=hotkeys.Features(True, True))
        self.tray.tick()
        old = self.tray.history
        self.assertEqual(old, hotkeys.DEFAULT_HISTORY)
        window = tray.desktop.lock(self.paths.runtime / "app.lock")
        self.addCleanup(os.close, window)
        capture = self.paths.runtime / "history-shortcut-capture"
        capture.write_text("capturing")
        self.tray.tick()
        capture.unlink()
        self.tray.tick()
        self.assertEqual(self.tray.history_key.registered[-1], old)

    def test_a_history_capture_left_by_a_closed_window_is_cleared(self):
        (self.paths.runtime / "history-shortcut-capture").write_text("capturing")
        self.tray.tick()  # No window holds app.lock: the flag is stale.
        self.assertFalse((self.paths.runtime / "history-shortcut-capture").exists())
        self.assertNotIn(None, self.tray.hotkey.registered)

    def test_a_pressed_shortcut_is_acknowledged_for_the_window(self):
        self.tray.tick()
        with patch.object(self.tray, "pressed") as pressed:
            self.tray.hotkey_dictation()
        pressed.assert_called_once()
        self.assertTrue(hotkeys.heard_recently(self.paths, "dictation", self.tray.shortcut))
        self.assertFalse(hotkeys.heard_recently(self.paths, "history", hotkeys.DEFAULT_HISTORY))
        self.tray.history = hotkeys.DEFAULT_HISTORY
        with patch.object(self.tray, "open_history") as opened:
            self.tray.hotkey_history()
        opened.assert_called_once()
        self.assertTrue(hotkeys.heard_recently(self.paths, "history", hotkeys.DEFAULT_HISTORY))

    def test_a_press_still_works_when_the_ack_cannot_be_written(self):
        with (
            patch.object(hotkeys, "record_heard", side_effect=OSError("full")),
            patch.object(self.tray, "pressed") as pressed,
        ):
            self.tray.hotkey_dictation()
        pressed.assert_called_once()

    def test_registration_result_is_shared_and_explained(self):
        self.tray.hotkey.refuse.add(hotkeys.PRESETS[1])
        with patch.object(tray.desktop, "platform_name", return_value="linux"):
            self.tray.apply(hotkeys.PRESETS[1])
        self.assertIn("keyboard settings", self.tray.icon.notifications[-1])
        self.tray.apply(hotkeys.PRESETS[2])
        self.assertTrue(hotkeys.shortcut_working(self.paths))

    def test_recent_copies_are_listed_and_copy_from_the_menu(self):
        store = clipstore.Store(self.paths.clipboard)
        first = store.add_text("first copy", now=100.0)
        store.add_text("second copy", now=200.0)
        store.close()
        self.use_features(True, True)
        self.tray.tick()
        self.assertEqual(
            [self.tray.row_text(i) for i in range(len(self.tray.rows))],
            ["second copy", "first copy"],
        )
        self.assertTrue(self.visible("second copy"))
        self.assertFalse(self.visible("Nothing copied yet."))
        self.assertFalse(self.visible("Turn on Clipboard history"))
        updates = self.tray.icon.updates
        self.tray.tick()  # Nothing changed: the menu is not rebuilt.
        self.assertEqual(self.tray.icon.updates, updates)
        with patch.object(self.tray.service, "copy_item") as copy:
            self.item("first copy").action()
        self.assertEqual(copy.call_args.args[0].id, first.id)
        self.assertIn("Copied", self.tray.icon.notifications[-1])

    def test_recent_copies_in_the_menu_are_capped_at_eight(self):
        store = clipstore.Store(self.paths.clipboard)
        for index in range(12):
            store.add_text(f"copy {index}", now=float(index + 1))
        store.close()
        self.use_features(False, True)
        self.tray.tick()
        self.assertEqual(len(self.tray.rows), tray.MENU_ROWS)
        self.assertEqual(tray.MENU_ROWS, 8)
        self.assertEqual(self.tray.row_text(0), "copy 11")
        self.assertEqual(self.tray.row_text(7), "copy 4")

    def test_recent_copies_hidden_until_clipboard_is_on(self):
        self.assertFalse(self.visible("Nothing copied yet."))
        self.assertTrue(self.visible("Turn on Clipboard history"))
        self.use_features(True, True)
        self.tray.tick()
        self.assertTrue(self.visible("Nothing copied yet."))
        self.item("Turn on Clipboard history").action()
        self.assertEqual(self.popen.call_args.args[0][-1], "--settings")

    def test_quit_closes_the_clipboard_store(self):
        store = self.tray.open_store()
        self.assertIsNotNone(store)
        self.tray.quit()
        self.assertIsNone(self.tray.store)
        with self.assertRaises(sqlite3.ProgrammingError):
            store.list(limit=1)

    def test_preview_text_is_one_line(self):
        def make(text: str, kind: str = "text", label: str = "") -> clipstore.Item:
            return dataclasses.replace(
                ITEM, kind=kind, text=text, label=label, width=640, height=480
            )

        self.assertEqual(clipcontrol.preview_text(make("  hello   world  ")), "hello world")
        self.assertEqual(clipcontrol.preview_text(make("x" * 80)), "x" * 60 + "…")
        self.assertEqual(clipcontrol.preview_text(make("", kind="image")), "Image 640×480")
        self.assertEqual(clipcontrol.preview_text(make("raw", label=" My Label ")), "My Label")

    def test_image_rows_look_up_their_thumbnail(self):
        thumb = Path(self.tray.paths.runtime) / "thumb.png"
        thumb.write_bytes(b"png")
        picture = dataclasses.replace(ITEM, kind="image", thumb_file="t.png", width=8, height=4)
        self.tray.rows = [picture, ITEM]
        self.tray.store = MagicMock()
        self.tray.store.thumb_path.return_value = thumb
        rows = [entry for entry in self.items() if id(entry) in self.tray.row_items]
        self.assertEqual(len(rows), tray.MENU_ROWS)
        self.assertEqual(self.tray.row_thumb(rows[0]), thumb)
        self.assertIsNone(self.tray.row_thumb(rows[1]))  # Text clip.
        self.assertIsNone(self.tray.row_thumb(rows[5]))  # Beyond the list.
        self.assertIsNone(self.tray.row_thumb(object()))  # Not a recent row.
        self.assertEqual(rows[0].text(None), "Image 8×4")  # Text stays as the fallback.
        self.tray.store.thumb_path.return_value = None  # The thumbnail file is gone.
        self.assertIsNone(self.tray.row_thumb(rows[0]))

    def test_fake_backend_keeps_text_rows(self):
        self.assertFalse(self.tray.thumbnails)  # Only pystray's GTK backends draw pictures.

    def test_image_label_wording(self):
        picture = dataclasses.replace(ITEM, kind="image", width=1280, height=720)
        self.assertEqual(clipcontrol.image_label(picture), "Image 1280×720")
        self.assertEqual(clipcontrol.image_label(dataclasses.replace(picture, width=0)), "Image")

    def test_second_launch_shows_the_running_apps_window(self):
        # Clicking the launcher while the tray runs must surface the window, not do nothing.
        held = tray.desktop.lock(self.paths.runtime / "menubar.lock")
        self.addCleanup(os.close, held)
        with patch.object(tray.desktop, "platform_name", return_value="linux"):
            self.assertEqual(tray.main(), 0)
        self.assertEqual(
            self.popen.call_args.args[0][1], str(Path(tray.__file__).with_name("app.py"))
        )

    def test_a_newer_release_appears_in_the_menu_and_updates_when_clicked(self):
        # The offer arrives from the background check; tick() adopts it.
        self.tray.start_update_check()
        self.tray.update_result = {"version": "9.9.9", "tag": "v9.9.9", "url": "https://x/t.gz"}
        self.tray.update_done = True
        self.tray.collect_update()
        entry = self.item("Update to 9.9.9")
        self.assertTrue(self.visible("Update to 9.9.9"))
        with patch.object(tray.updates, "start_updater") as start:
            entry.action()
        start.assert_called_once_with("9.9.9", "https://x/t.gz")
        # Once started, the menu offers a fresh check.
        self.assertEqual(self.item("Check for Updates").text(None), "Check for Updates…")

    def test_without_an_update_the_menu_just_stays_clean(self):
        self.tray.start_update_check()
        self.tray.update_result = None
        self.tray.update_done = True
        self.tray.collect_update()
        with self.assertRaises(AssertionError):
            self.item("Update to")

    def test_a_failed_update_check_is_quiet(self):
        self.tray.start_update_check()
        self.tray.update_result = tray.updates.UpdateError("Offline. Try again.")
        self.tray.update_done = True
        self.tray.collect_update()
        self.assertEqual(self.tray.icon.notifications, [])

    def test_manual_update_check_forces_a_new_request_and_reports_failure(self):
        with (
            patch.object(self.tray, "start_update_check", self.real_start_update_check),
            patch.object(
                tray.updates, "check", side_effect=tray.updates.UpdateError("Offline.")
            ) as check,
        ):
            self.item("Check for Updates").action()
            deadline = time.monotonic() + 2
            while not self.tray.update_done and time.monotonic() < deadline:
                time.sleep(0.01)
            self.tray.collect_update()
        check.assert_called_once_with(self.tray.paths, force=True)
        self.assertIn("Offline.", self.tray.icon.notifications)


if __name__ == "__main__":
    unittest.main()
