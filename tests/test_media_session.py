"""Tests for the Windows media keys (SMTC) bridge and its wiring."""

from unittest.mock import MagicMock

from src.core.models import Preferences
from src.platforms.media_session import (
    BUTTON_COMMANDS,
    _STATUS_CLOSED,
    _STATUS_PAUSED,
    _STATUS_PLAYING,
    WindowsMediaSession,
)


class FakeDisplayUpdater:
    def __init__(self):
        self.type = None
        self.music_properties = MagicMock()
        self.thumbnail = None
        self.updated = 0
        self.cleared = 0

    def update(self):
        self.updated += 1

    def clear_all(self):
        self.cleared += 1


class FakeControls:
    def __init__(self):
        self.is_enabled = None
        self.playback_status = None
        self.playback_rate = None
        self.is_play_enabled = None
        self.is_pause_enabled = None
        self.is_stop_enabled = None
        self.is_next_enabled = None
        self.is_previous_enabled = None
        self.timeline_updates = []
        self.display_updater = FakeDisplayUpdater()

    def update_timeline_properties(self, props):
        self.timeline_updates.append(props)


def _session_with_fake_controls():
    session = WindowsMediaSession(on_command=lambda cmd: None)
    controls = FakeControls()
    session._controls = controls
    return session, controls


class TestButtonMapping:
    def test_all_standard_buttons_mapped(self):
        assert BUTTON_COMMANDS == {
            0: "play",
            1: "pause",
            2: "stop",
            7: "previous",
            6: "next",
        }

    def test_unknown_buttons_are_ignored(self):
        dispatched = []
        session = WindowsMediaSession(on_command=dispatched.append)
        session._on_button_pressed(None, type("Args", (), {"button": 99})())
        assert dispatched == []


class TestSessionStateMachine:
    def test_inactive_keys_are_released(self):
        session, controls = _session_with_fake_controls()

        session.set_keys_active(False)

        assert controls.is_enabled is False
        assert controls.playback_status == _STATUS_CLOSED

    def test_active_playing_status(self):
        session, controls = _session_with_fake_controls()

        session.set_keys_active(True)
        session.set_playing(True)

        assert controls.is_enabled is True
        assert controls.playback_status == _STATUS_PLAYING
        assert controls.is_play_enabled and controls.is_pause_enabled
        assert controls.is_stop_enabled and controls.is_next_enabled
        assert controls.is_previous_enabled

    def test_active_paused_status(self):
        session, controls = _session_with_fake_controls()

        session.set_keys_active(True)
        session.set_playing(False)

        assert controls.is_enabled is True
        assert controls.playback_status == _STATUS_PAUSED

    def test_metadata_display_and_timeline(self):
        session, controls = _session_with_fake_controls()

        session.update_track(title="Song", artist="Artist", duration_ms=200_000, progress_ms=30_000, speed=1.0)

        updater = controls.display_updater
        updater.music_properties.title = "Song"
        updater.music_properties.artist = "Artist"
        assert updater.updated == 1
        assert len(controls.timeline_updates) == 1

    def test_partial_metadata_merges(self):
        session, controls = _session_with_fake_controls()

        session.update_track(title="Song", artist="Artist")
        session.update_track(progress_ms=42_000, speed=0.0)

        updater = controls.display_updater
        assert updater.music_properties.title == "Song"
        assert updater.music_properties.artist == "Artist"
        assert session._progress_ms == 42_000
        assert session._speed == 0.0

    def test_clear_resets_display(self):
        session, controls = _session_with_fake_controls()

        session.update_track(title="Song", artist="Artist")
        session.clear()

        updater = controls.display_updater
        assert updater.cleared == 1
        assert session._title == "" and session._artist == ""
        assert session._art_ref is None

    def test_updates_before_start_are_noop(self):
        session = WindowsMediaSession(on_command=lambda cmd: None)
        # No _controls: all of these must not raise.
        session.set_keys_active(True)
        session.set_playing(True)
        session.update_track(title="Song")
        session.clear()

    def test_stop_before_start_is_noop(self):
        session = WindowsMediaSession(on_command=lambda cmd: None)
        session.stop()  # must not raise or spawn a thread
        assert session._thread is None


class TestPreference:
    def test_default_enabled(self):
        assert Preferences().smtc_enabled is True
