"""
Windows System Media Transport Controls (SMTC) bridge for the Sendspin player.

Registers this app as a Windows media session so the standard media controls
(keyboard media keys, headset buttons, the taskbar/lock-screen media flyout)
drive Music Assistant playback, and so the system media overlay shows the
current track (title/artist/artwork).

Requires the PyWinRT ``winrt-Windows.Media`` projections (see
requirements.txt). When they are unavailable the session stays a no-op and
the rest of the app is unaffected.

Threading model:
- A dedicated thread owns a hidden Win32 message window (SMTC needs an HWND
  owned by the process) and the SystemMediaTransportControls object.
- Playback updates arrive from the Sendspin callbacks (event-loop thread);
  WinRT objects are agile, so touching them from the loop thread is fine.
  A lock serializes concurrent mutations.
- Button events arrive on WinRT threadpool threads and are forwarded to
  ``on_command`` verbatim ("play"/"pause"/"stop"/"next"/"previous").
"""

import asyncio
import logging
import threading
from datetime import timedelta
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# SystemMediaTransportControlsButton enum values (stable WinRT ABI numbers).
BUTTON_PLAY = 0
BUTTON_PAUSE = 1
BUTTON_STOP = 2
BUTTON_NEXT = 6
BUTTON_PREVIOUS = 7

# SMTC button -> abstract command string consumed by main._on_media_key_command.
BUTTON_COMMANDS = {
    BUTTON_PLAY: "play",
    BUTTON_PAUSE: "pause",
    BUTTON_STOP: "stop",
    BUTTON_PREVIOUS: "previous",
    BUTTON_NEXT: "next",
}

# MediaPlaybackStatus / MediaPlaybackType enum values.
_STATUS_CLOSED = 0
_STATUS_STOPPED = 2
_STATUS_PLAYING = 3
_STATUS_PAUSED = 4
_TYPE_MUSIC = 1

_READY_TIMEOUT = 5.0


def _timeline_properties():
    """New SystemMediaTransportControlsTimelineProperties (import deferred)."""
    from winrt.windows.media import SystemMediaTransportControlsTimelineProperties

    return SystemMediaTransportControlsTimelineProperties()


class WindowsMediaSession:
    """Owns the SMTC session for the Sendspin player (no-op without WinRT)."""

    def __init__(self, on_command: Callable[[str], None], loop: Optional[asyncio.AbstractEventLoop] = None):
        self._on_command = on_command
        self._loop = loop

        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._stopping = False

        self._lock = threading.Lock()
        self._controls = None  # SystemMediaTransportControls
        self._token = None  # button-pressed event token
        self._hwnd = None

        # Last known playback state (guarded by _lock)
        self._keys_active = False
        self._playing = False
        self._title = ""
        self._artist = ""
        self._duration_ms = 0
        self._progress_ms = 0
        self._speed = 0.0
        self._art_bytes: Optional[bytes] = None
        self._art_ref = None
        self._art_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> bool:
        """Spawn the session thread. Returns True when SMTC became available."""
        if self._thread is not None and self._thread.is_alive():
            return self._controls is not None
        self._ready.clear()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="smtc-session", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=_READY_TIMEOUT)
        if self._controls is None:
            logger.info("Windows media session unavailable (winrt Windows.Media projections missing?)")
            return False
        logger.info("Windows media session registered (media keys bound to Sendspin player)")
        return True

    def stop(self) -> None:
        """Tear the session down and release the media keys."""
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        self._stopping = True
        hwnd = self._hwnd
        if hwnd:
            try:
                import win32con
                import win32gui

                win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception as e:
                logger.debug(f"SMTC window close failed: {e}")
        thread.join(timeout=_READY_TIMEOUT)
        self._thread = None
        logger.info("Windows media session released")

    # ------------------------------------------------------------------ updates

    def set_keys_active(self, active: bool) -> None:
        """True while Music Assistant is connected (we own the media keys)."""
        with self._lock:
            self._keys_active = bool(active)
        self._apply_all()

    def set_playing(self, playing: bool) -> None:
        with self._lock:
            self._playing = bool(playing)
        self._apply_all()

    def update_track(
        self,
        title: Optional[str] = None,
        artist: Optional[str] = None,
        duration_ms: Optional[int] = None,
        progress_ms: Optional[int] = None,
        speed: Optional[float] = None,
    ) -> None:
        """Merge a (partial) metadata update into the displayed track."""
        with self._lock:
            if title is not None:
                self._title = str(title)
            if artist is not None:
                self._artist = str(artist)
            if duration_ms is not None:
                self._duration_ms = max(0, int(duration_ms))
            if progress_ms is not None:
                self._progress_ms = max(0, int(progress_ms))
            if speed is not None:
                self._speed = float(speed)
        self._apply_display()
        self._apply_timeline()
        self._apply_all()

    def update_artwork(self, data: bytes) -> None:
        """Queue an artwork frame for the system media overlay."""
        if not data:
            return
        with self._lock:
            if self._art_bytes == data:
                return
            self._art_bytes = data
        if self._loop is None or self._loop.is_closed():
            return
        try:
            self._loop.call_soon_threadsafe(self._schedule_artwork_task, data)
        except RuntimeError:
            pass

    def clear(self) -> None:
        """Drop all displayed track info (e.g. stream ended)."""
        with self._lock:
            self._title = ""
            self._artist = ""
            self._duration_ms = 0
            self._progress_ms = 0
            self._speed = 0.0
            self._art_bytes = None
            self._art_ref = None
        self._apply_display()
        self._apply_timeline()
        self._apply_all()

    # ------------------------------------------------------------------ internals

    def _schedule_artwork_task(self, data: bytes) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        if self._art_task is not None and not self._art_task.done():
            self._art_task.cancel()
        self._art_task = self._loop.create_task(self._load_artwork(data))

    async def _load_artwork(self, data: bytes) -> None:
        from winrt.windows.storage.streams import (
            DataWriter,
            InMemoryRandomAccessStream,
            RandomAccessStreamReference,
        )

        try:
            stream = InMemoryRandomAccessStream()
            writer = DataWriter(stream)
            writer.write_bytes(data)
            await writer.store_async()
            await writer.flush_async()
            writer.detach_stream()
            ref = RandomAccessStreamReference.create_from_stream(stream)
            with self._lock:
                self._art_ref = ref
            self._apply_display()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"SMTC artwork update failed: {e}")

    def _apply_all(self) -> None:
        with self._lock:
            controls = self._controls
            if controls is None:
                return
            try:
                controls.is_enabled = self._keys_active
                if self._keys_active:
                    controls.playback_status = (
                        _STATUS_PLAYING if self._playing else _STATUS_PAUSED
                    )
                    controls.is_play_enabled = True
                    controls.is_pause_enabled = True
                    controls.is_stop_enabled = True
                    controls.is_next_enabled = True
                    controls.is_previous_enabled = True
                    controls.playback_rate = self._speed
                else:
                    controls.playback_status = _STATUS_CLOSED
            except Exception as e:
                logger.debug(f"SMTC state update failed: {e}")

    def _apply_display(self) -> None:
        with self._lock:
            controls = self._controls
            if controls is None:
                return
            try:
                updater = controls.display_updater
                updater.type = _TYPE_MUSIC
                if self._title or self._artist:
                    props = updater.music_properties
                    props.title = self._title
                    props.artist = self._artist
                    if self._art_ref is not None:
                        updater.thumbnail = self._art_ref
                else:
                    updater.clear_all()
                updater.update()
            except Exception as e:
                logger.debug(f"SMTC display update failed: {e}")

    def _apply_timeline(self) -> None:
        with self._lock:
            controls = self._controls
            if controls is None:
                return
            try:
                props = _timeline_properties()
                props.position = timedelta(milliseconds=self._progress_ms)
                if self._duration_ms > 0:
                    props.end_time = timedelta(milliseconds=self._duration_ms)
                controls.update_timeline_properties(props)
            except Exception as e:
                logger.debug(f"SMTC timeline update failed: {e}")

    # ------------------------------------------------------------------ session thread

    def _run(self) -> None:
        try:
            self._run_inner()
        except Exception as e:
            logger.info(f"Windows media session failed to start: {e}")
        finally:
            self._ready.set()

    def _run_inner(self) -> None:
        import ctypes

        import win32api
        import win32con
        import win32gui

        from winrt.windows.media.interop import get_for_window

        # WinRT must be initialized on this thread before touching projections.
        # Never uninitialized afterwards: releasing the controls object after
        # RoUninitialize crashes at process exit.
        combase = ctypes.WinDLL("combase")
        combase.RoInitialize(1)  # RO_INIT_SINGLETHREADED

        h_inst = win32api.GetModuleHandle(None)

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == win32con.WM_CLOSE:
                win32gui.DestroyWindow(hwnd)
                return 0
            if msg == win32con.WM_DESTROY:
                win32gui.PostQuitMessage(0)
                return 0
            return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

        wc = win32gui.WNDCLASS()
        wc.lpszClassName = "HAWindowsMediaSession"
        wc.lpfnWndProc = wnd_proc
        wc.hInstance = h_inst
        class_atom = win32gui.RegisterClass(wc)
        hwnd = win32gui.CreateWindowEx(0, class_atom, "HA Windows media", 0, 0, 0, 0, 0, 0, 0, h_inst, None)
        self._hwnd = hwnd

        controls = get_for_window(hwnd)
        token = controls.add_button_pressed(self._on_button_pressed)

        with self._lock:
            self._controls = controls
            self._token = token
        # Apply whatever state was cached while the thread was starting.
        self._apply_all()
        self._apply_display()
        self._apply_timeline()

        # Message pump; returns when the window is destroyed (stop()).
        win32gui.PumpMessages()

        with self._lock:
            try:
                controls.remove_button_pressed(token)
                controls.is_enabled = False
            except Exception:
                pass
            self._controls = None
            self._token = None
        self._hwnd = None

    def _on_button_pressed(self, sender, args) -> None:
        try:
            command = BUTTON_COMMANDS.get(int(args.button))
            if command is not None and self._on_command is not None:
                self._on_command(command)
        except Exception as e:
            logger.debug(f"SMTC button dispatch failed: {e}")
