"""Tests for the Sendspin audio receiver.

These tests cover the logic that does not require a real Music Assistant
server: client id persistence, server command handling (volume/mute), metadata
callbacks, audio chunk queueing and device info parsing.
"""

import asyncio
import os
import sys
import winreg
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import pytest

from src.sendspin_player import player as player_module
from src.sendspin_player.player import SendspinReceiver


class TestClientId:
    def test_load_or_create_identity_persists(self, tmp_path):
        recv = SendspinReceiver(name="Test")
        with patch("src.sendspin_player.player.get_user_data_dir", return_value=tmp_path):
            ident1 = recv._load_or_create_identity()
            ident2 = recv._load_or_create_identity()
        assert ident1.peer_id == ident2.peer_id

    def test_identity_peer_id_is_base64url(self, tmp_path):
        import re

        recv = SendspinReceiver(name="Test")
        with patch("src.sendspin_player.player.get_user_data_dir", return_value=tmp_path):
            ident = recv._load_or_create_identity()
        # base64url, unpadded, ~43 chars
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", ident.peer_id)


class TestDeviceInfo:
    @patch("winreg.OpenKey")
    @patch("winreg.QueryValueEx")
    def test_parses_hardware(self, mock_query, mock_open):
        mock_query.side_effect = [
            ("Micro-Star International Co., Ltd.", winreg.REG_SZ),
            ("MS-7C67", winreg.REG_SZ),
        ]
        product, manufacturer = player_module.get_device_info()
        assert product == "MS-7C67"
        assert manufacturer == "Micro-Star International Co., Ltd."

    @patch("winreg.OpenKey", side_effect=OSError("boom"))
    def test_fallback_on_error(self, mock_open):
        product, manufacturer = player_module.get_device_info()
        assert product == "Windows PC"
        assert manufacturer == "Microsoft"

    def test_get_hostname(self):
        name = player_module.get_hostname()
        assert name and len(name) > 0


def _make_command_payload(command_value: str, **fields):
    """Build a ServerCommandPayload-like object with the given player command."""
    payload = MagicMock()
    player_cmd = MagicMock()
    command = MagicMock()
    command.value = command_value
    player_cmd.command = command
    for key, value in fields.items():
        setattr(player_cmd, key, value)
    payload.player = player_cmd
    return payload


class TestServerCommand:
    def _playing_receiver(self):
        recv = SendspinReceiver(name="Test")
        recv._playing = True  # server volume/mute only applies while playing
        return recv

    def test_volume_command_while_playing(self):
        recv = self._playing_receiver()
        volumes = []
        recv.set_volume_callback(lambda vol, muted: volumes.append((vol, muted)))
        with patch.object(SendspinReceiver, "_report_player_state"):
            recv._on_server_command(_make_command_payload("volume", volume=42))
        assert recv.volume_percent == 42
        assert volumes == [(42, False)]

    def test_volume_command_ignored_while_stopped(self):
        """MA replays stored volume/mute at connect; nothing is playing then,
        so the system volume must stay untouched (launch-mute regression)."""
        recv = SendspinReceiver(name="Test")
        volumes = []
        recv.set_volume_callback(lambda vol, muted: volumes.append((vol, muted)))
        recv._set_system_volume = MagicMock()
        recv._set_system_mute = MagicMock()
        with patch.object(SendspinReceiver, "_report_player_state"):
            recv._on_server_command(_make_command_payload("volume", volume=42))
            recv._on_server_command(_make_command_payload("mute", mute=True))
        recv._set_system_volume.assert_not_called()
        recv._set_system_mute.assert_not_called()
        assert volumes == []

    def test_volume_clamped_at_set(self):
        recv = self._playing_receiver()
        with patch.object(SendspinReceiver, "_report_player_state"):
            recv._on_server_command(_make_command_payload("volume", volume=150))
        assert recv.volume_percent == 100

    def test_mute_command_while_playing(self):
        recv = self._playing_receiver()
        volumes = []
        recv.set_volume_callback(lambda vol, muted: volumes.append((vol, muted)))
        with patch.object(SendspinReceiver, "_report_player_state"):
            recv._on_server_command(_make_command_payload("mute", mute=True))
        assert recv._muted is True
        assert volumes == [(recv.volume_percent, True)]

    def test_no_player_payload_ignored(self):
        recv = SendspinReceiver(name="Test")
        payload = MagicMock()
        payload.player = None
        with (patch.object(SendspinReceiver, "_notify_volume") as mock_notify,):
            recv._on_server_command(payload)
        mock_notify.assert_not_called()

    def test_apply_local_volume_mutes_at_zero(self):
        recv = SendspinReceiver(name="Test")
        recv.apply_local_volume(0)
        assert recv.volume_percent == 0
        assert recv._muted is True
        recv.apply_local_volume(30)
        assert recv._muted is False


class TestMetadata:
    def test_title_callback(self):
        recv = SendspinReceiver(name="Test")
        received = []
        recv.set_metadata_callback(received.append)
        state = MagicMock()
        metadata = MagicMock()
        metadata.title = "Song Title"
        metadata.artist = "Artist"
        metadata.progress = None
        state.metadata = metadata
        with patch.object(SendspinReceiver, "_set_playing"):
            recv._on_metadata(state)
        assert received == [{"title": "Song Title", "artist": "Artist"}]

    def test_artist_fallback(self):
        recv = SendspinReceiver(name="Test")
        received = []
        recv.set_metadata_callback(received.append)
        state = MagicMock()
        metadata = MagicMock()
        metadata.title = None
        metadata.artist = "Artist Name"
        metadata.progress = None
        state.metadata = metadata
        with patch.object(SendspinReceiver, "_set_playing"):
            recv._on_metadata(state)
        assert received == [{"title": "", "artist": "Artist Name"}]

    def test_no_metadata_ignored(self):
        recv = SendspinReceiver(name="Test")
        received = []
        recv.set_metadata_callback(received.append)
        state = MagicMock()
        state.metadata = None
        recv._on_metadata(state)
        assert received == []


class TestAudioChunk:
    def _ready_player(self):
        player = MagicMock()
        player.is_ready.return_value = True
        return player

    def test_pcm_chunk_forwarded_to_player(self):
        recv = SendspinReceiver(name="Test")
        recv._player = self._ready_player()
        audio_format = MagicMock()
        audio_format.codec.value = "pcm"
        recv._on_audio_chunk(12345, b"\x00" * 4800, audio_format)
        recv._player.enqueue.assert_called_once_with(12345, b"\x00" * 4800)

    def test_non_pcm_chunk_dropped(self):
        recv = SendspinReceiver(name="Test")
        recv._player = self._ready_player()
        audio_format = MagicMock()
        audio_format.codec.value = "flac"
        recv._on_audio_chunk(0, b"\x00" * 4800, audio_format)
        recv._player.enqueue.assert_not_called()

    def test_chunk_ignored_when_no_player(self):
        recv = SendspinReceiver(name="Test")
        recv._player = None
        audio_format = MagicMock()
        audio_format.codec.value = "pcm"
        recv._on_audio_chunk(0, b"\x00" * 4800, audio_format)  # should not raise


class TestPlayback:
    """The playback path is PortAudio callback mode (SyncAudioPlayer); these
    tests drive the callback directly instead of an asyncio loop."""

    def _make_player(self, compute_play_time=None, now_us=0):
        from src.sendspin_player.sync_audio_player import SyncAudioPlayer

        player = SyncAudioPlayer(
            compute_play_time=compute_play_time or (lambda ts: ts),
            now_us=lambda: now_us,
            is_synced=lambda: True,
            on_skew=lambda ms, ok: None,
        )
        player._stream = MagicMock()  # pretend started so enqueue() accepts data
        player._started = True
        player._stream.time = 0.0
        return player

    def _out_buffer(self, frames=2048):
        import ctypes

        return (ctypes.c_char * (frames * 4))()  # int16 stereo

    def _silence(self, frames=2048):
        return b"\x00" * (frames * 4)

    def test_callback_fills_silence_before_startup_buffer(self):
        player = self._make_player(now_us=60_000_000)
        for i in range(12):  # below _MIN_CHUNKS_TO_START(16)
            player.enqueue(i * 10000, b"\x01" * 4800)

        out = self._out_buffer()
        mock_time = MagicMock()
        mock_time.outputBufferDacTime = 100.0
        player._audio_callback(out, 2048, mock_time, None)

        # Start gate: not enough buffered chunks yet -> pure silence
        assert out.raw == self._silence()

    def test_callback_writes_pcm_when_due_and_buffered(self):
        player = self._make_player(now_us=60_000_000)
        for i in range(16):  # reach the startup threshold
            player.enqueue(1000 + i * 10000, b"\x01" * 4800)  # due (play_at << now)

        out = self._out_buffer()
        mock_time = MagicMock()
        mock_time.outputBufferDacTime = 100.0
        player._audio_callback(out, 2048, mock_time, None)

        # 16 due chunks -> real PCM written, not silence
        assert out.raw != self._silence()
        assert b"\x01" in out.raw

    def test_callback_respects_schedule(self):
        player = self._make_player(now_us=0)
        # Scheduled far in the future: play_at = ts >> loop_us(0)
        for i in range(16):
            player.enqueue(61_000_000 + i * 10000, b"\x01" * 4800)

        out = self._out_buffer()
        mock_time = MagicMock()
        mock_time.outputBufferDacTime = 0.0
        player._audio_callback(out, 2048, mock_time, None)

        # Not due yet -> pure silence (future-scheduled chunks wait)
        assert out.raw == self._silence()


class TestReanchorAndRecovery:
    """Re-anchor must target the PENDING audio, never the stale stream-start
    timestamp, and a starved consumer must recover when fresh chunks arrive.

    Field bug: after a silent MA reconnect the cursor was re-anchored to the
    old stream's first chunk every cooldown window, marching the reported
    skew backwards forever (-473 ms per 5 s) while audio stayed silent.
    """

    def _make_player(self, state):
        from src.sendspin_player.sync_audio_player import SyncAudioPlayer

        player = SyncAudioPlayer(
            compute_play_time=lambda ts: ts,  # identity: play time == server ts
            now_us=lambda: state["now"],
            is_synced=lambda: True,
            on_skew=lambda ms, ok: None,
        )
        player._stream = MagicMock()
        player._started = True
        return player

    def _out_buffer(self, frames=2048):
        import ctypes

        return (ctypes.c_char * (frames * 4))()

    def _silence(self, frames=2048):
        return b"\x00" * (frames * 4)

    def test_reanchor_targets_pending_chunk_not_stream_start(self):
        state = {"now": 6_500_000}  # past the 5 s re-anchor cooldown
        player = self._make_player(state)
        player._first_ts = 0  # stale stream-start anchor
        player.enqueue(5_000_000, b"\x01" * 4800)  # pending chunk at ts=5 s
        player._has_played = True
        player._cursor_us = 4_000_000  # stranded 1 s behind pending audio

        player._apply_correction(loop_us=5_000_000)

        # Re-anchored to the pending chunk's play time, NOT the stale ts=0
        assert player._cursor_us == 5_000_000

    def test_reanchor_skipped_when_queue_empty(self):
        state = {"now": 6_500_000}
        player = self._make_player(state)
        player._first_ts = 0
        player._has_played = True
        player._cursor_us = 4_000_000  # large skew, but nothing pending

        player._apply_correction(loop_us=5_000_000)

        # No pending audio -> no reset (the old code anchored to ts=0 here,
        # injecting the stream age as a fake skew)
        assert player._cursor_us == 4_000_000

    def test_underrun_recursor_targets_pending_chunk(self):
        state = {"now": 4_000_000}
        player = self._make_player(state)
        player._first_ts = 0
        player.enqueue(5_000_000, b"\x01" * 4800)  # future-scheduled
        player._has_played = True
        mock_time = MagicMock()
        mock_time.outputBufferDacTime = 0.0
        status = MagicMock()
        status.output_underrun = True

        player._audio_callback(self._out_buffer(), 2048, mock_time, status)

        # Underrun re-cursor took the pending chunk (5 s), not the stale
        # stream start (0)
        assert player._cursor_us == 5_000_000

    def test_starved_cursor_recovery_triggers_and_applies(self):
        state = {"now": 10_000_000}
        player = self._make_player(state)
        player._has_played = True
        player._first_ts = 0
        player._last_consume_loop = 8_000_000  # consumer idle 2 s

        player.enqueue(11_000_000, b"\x01" * 4800)
        assert player._pending_reanchor_ts == 11_000_000

        # The PortAudio callback applies the recovery
        mock_time = MagicMock()
        mock_time.outputBufferDacTime = 0.0
        player._audio_callback(self._out_buffer(), 2048, mock_time, None)

        assert player._first_ts == 11_000_000
        assert player._pending_reanchor_ts is None
        assert player._cursor_us == 11_000_000  # play time of the fresh chunk

    def test_no_recovery_when_consumer_active(self):
        state = {"now": 10_000_000}
        player = self._make_player(state)
        player._has_played = True
        player._last_consume_loop = 9_900_000  # consumed 100 ms ago

        player.enqueue(10_000_000, b"\x01" * 4800)
        assert player._pending_reanchor_ts is None

    def test_reset_stream_state_clears_timeline_keeps_stream(self):
        state = {"now": 0}
        player = self._make_player(state)
        player.enqueue(123, b"\x01" * 4800)
        player._first_ts = 123
        player._has_played = True
        player._cursor_us = 999
        player._last_consume_loop = 5

        player.reset_stream_state()

        assert player._queue.empty()
        assert player._leftover is None
        assert player._first_ts is None
        assert player._has_played is False
        assert player._cursor_us == 0
        assert player._last_consume_loop is None
        assert player._pending_reanchor_ts is None
        assert player._stream is not None  # the open stream is untouched

    def test_start_player_resets_reused_player(self):
        recv = SendspinReceiver(name="Test")
        recv._output_device = None
        existing = MagicMock()
        existing.device = None
        recv._player = existing
        with patch.object(player_module, "SyncAudioPlayer") as sap_cls:
            recv._start_player()
        # A new stream must not inherit the old timeline
        existing.reset_stream_state.assert_called_once()
        existing.start.assert_called_once()
        sap_cls.assert_not_called()  # same device -> player reused


class TestOutputDeviceFallback:
    """start() must try the WASAPI entry, then the same name on MME, then the
    system default - a WASAPI rate rejection (issue #16) may not silence or
    misroute music playback."""

    @staticmethod
    def _fake_sd(fail_indices):
        """Build a fake sounddevice module whose RawOutputStream fails for the
        given device indices and succeeds otherwise."""
        sd = MagicMock()
        streams = []

        def raw_output_stream(**kwargs):
            stream = MagicMock()
            stream.device = kwargs.get("device")
            if kwargs.get("device") in fail_indices:
                raise Exception("Error opening RawOutputStream: Invalid sample rate [PaErrorCode -9997]")
            streams.append(stream)
            return stream

        sd.RawOutputStream.side_effect = raw_output_stream
        sd.streams = streams
        return sd

    def _run_start(self, sd, device_name="Analog (3+4) (RME Babyface Pro)"):
        from src.sendspin_player.sync_audio_player import SyncAudioPlayer

        player = SyncAudioPlayer(
            compute_play_time=lambda ts: ts,
            now_us=lambda: 0,
            is_synced=lambda: True,
            on_skew=lambda ms, ok: None,
            device=device_name,
        )
        with patch.dict(sys.modules, {"sounddevice": sd}):
            player.start()
        return player

    @patch("src.core.audio_output.resolve_output_device", return_value=30)
    @patch("src.core.audio_output.resolve_output_device_mme", return_value=None)
    def test_wasapi_failure_falls_back_to_system_default(self, _mme, _wasapi):
        sd = self._fake_sd(fail_indices={30})
        self._run_start(sd)

        # Tried WASAPI 30, then system default (None)
        assert self._attempted(sd) == [30, None]
        assert sd.streams[-1].device is None
        assert sd.streams[-1].start.called

    @patch("src.core.audio_output.resolve_output_device", return_value=30)
    @patch("src.core.audio_output.resolve_output_device_mme", return_value=7)
    def test_wasapi_failure_tries_mme_variant_first(self, _mme, _wasapi):
        sd = self._fake_sd(fail_indices={30})
        self._run_start(sd)

        # WASAPI rejected -> MME idx 7 opened, system default never touched
        assert self._attempted(sd) == [30, 7]
        assert sd.streams[-1].device == 7
        assert sd.streams[-1].start.called

    @patch("src.core.audio_output.resolve_output_device", return_value=30)
    @patch("src.core.audio_output.resolve_output_device_mme", return_value=None)
    def test_everything_failing_raises(self, _mme, _wasapi):
        sd = self._fake_sd(fail_indices={30, None})
        with pytest.raises(Exception):
            self._run_start(sd)
        assert self._attempted(sd) == [30, None]

    @staticmethod
    def _attempted(sd):
        return [c.kwargs.get("device") for c in sd.RawOutputStream.call_args_list]
