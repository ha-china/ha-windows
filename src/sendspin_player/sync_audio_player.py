"""SyncAudioPlayer: PortAudio callback-mode synchronized playback.

Sendspin official design: the DAC clock drives playback. sounddevice runs a
callback on the PortAudio thread and `time_info.outputBufferDacTime` tells us
exactly when the output buffer reaches the speaker. Incoming chunks carry the
server timeline; `compute_play_time` maps it onto the shared loop clock. The
callback compares the mapped DAC moment against each chunk's scheduled play
instant and writes real PCM only when due - silence otherwise.

The cursor only ever moves by consuming audio. When skew runs away (stalled
stream, mid-track reconnect, clock shift), the cursor is re-anchored to the
*pending* audio's scheduled play instant - never to the stream-start
timestamp, which would inject the stream's whole age as a fake skew and, fed
back every cooldown window, made the reported offset march backwards forever
(seen as -473 ms per 5 s in the field). If the consumer starves and fresh
chunks arrive afterwards, the cursor is re-anchored to the fresh chunk so
playback resumes at the live edge.
"""

from __future__ import annotations

import logging
import queue
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# PCM format (must match the ClientHello supported format advertised upstream).
SAMPLE_RATE = 48000
CHANNELS = 2
BIT_DEPTH = 16
_BYTES_PER_FRAME = CHANNELS * (BIT_DEPTH // 8)  # 4 bytes / frame (int16 stereo)


class SyncAudioPlayer:
    """PortAudio callback-mode player aligned to the server timeline."""

    _MIN_CHUNKS_TO_START = 16  # buffer this many chunks before first sound
    _BLOCKSIZE = 2048  # PortAudio frames per callback (~42 ms @ 48 kHz)
    _REANCHOR_THRESHOLD_US = 500000  # reset cursor if skew exceeds this
    _REANCHOR_COOLDOWN_US = 5000000
    _STARVED_RESTART_IDLE_US = 1_000_000  # consumer idle 1 s -> stranded cursor
    _STARVE_LOG_INTERVAL_US = 5_000_000  # re-WARN starvation every 5 s
    _QUEUE_CAP = 64  # must stay ABOVE the startup gate (16) or silence forever
    _BACKLOG_LOG_INTERVAL_US = 5_000_000  # re-WARN backlog drops every 5 s

    def __init__(
        self,
        compute_play_time: Callable[[int], int],
        now_us: Callable[[], int],
        is_synced: Callable[[], bool],
        on_skew: Callable[[int, bool], None],
        device: Optional[str] = None,
    ) -> None:
        self._compute_play_time = compute_play_time
        self._now_us = now_us
        self._is_synced = is_synced
        self._on_skew = on_skew
        self.device = device  # output device name, None = system default
        self._queue: "queue.Queue[tuple[int, bytes]]" = queue.Queue()
        self._leftover: Optional[tuple[int, bytes]] = None  # partial chunk tail
        self._stream = None
        self._started = False
        self._dac_loop_samples: list[tuple[float, float]] = []
        self._dac_loop_ratio = 1.0
        self._cursor_us = 0
        self._cursor_rem_us = 0  # sub-µs remainder for exact sample pacing
        self._first_ts: Optional[int] = None
        self._has_played = False
        self._last_reanchor_loop = 0
        self._last_consume_loop: Optional[int] = None  # loop time of last consumed sample
        self._pending_reanchor_ts: Optional[int] = None  # starvation recovery, set by enqueue
        self._starve_since_loop: Optional[int] = None  # starvation episode logging
        self._last_backlog_log_us = 0  # backlog-drop warning rate limit
        self._frames_since_report = 0

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        if self._stream is not None:
            return
        import sounddevice as sd

        device_id = None
        if self.device:
            from src.core.audio_output import resolve_output_device

            device_id = resolve_output_device(self.device)

        # Open ladder: the WASAPI entry first (matches the tray menu name),
        # then the same name on MME - the Windows mixer resamples there, which
        # rescues interfaces whose WASAPI side rejects our 48 kHz stream
        # (issue #16) - and finally the system default, so music never goes
        # silent because of a stale selection.
        candidates: list = []
        if device_id is not None:
            candidates.append(device_id)
            from src.core.audio_output import resolve_output_device_mme

            mme_id = resolve_output_device_mme(self.device)
            if mme_id is not None and mme_id != device_id:
                candidates.append(mme_id)
            candidates.append(None)
        else:
            candidates.append(None)

        last_error: Optional[Exception] = None
        for candidate in candidates:
            try:
                self._stream = sd.RawOutputStream(
                    samplerate=SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=self._BLOCKSIZE,
                    callback=self._audio_callback,
                    latency="high",
                    device=candidate,
                )
                self._stream.start()
                last_error = None
                break
            except Exception as e:
                last_error = e
                if self._stream is not None:
                    try:
                        self._stream.close()
                    except Exception:
                        pass
                    self._stream = None
                target = (
                    self.device
                    if candidate == device_id
                    else (f"idx {candidate}" if candidate is not None else "system default")
                )
                logger.warning(f"SyncAudioPlayer: failed to open output device ({target}): {e}")

        if last_error is not None:
            raise last_error

        active = sd.query_devices(self._stream.device)
        hostapi = sd.query_hostapis(active["hostapi"])["name"]
        logger.info(
            "SyncAudioPlayer: stream started on [%s] %s (blocksize=%d, latency=high)",
            hostapi,
            active["name"],
            self._BLOCKSIZE,
        )
        self._started = True

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as e:
                logger.debug(f"SyncAudioPlayer stop error: {e}")
            self._stream = None
        self._started = False
        self._drain()
        self._leftover = None
        self._cursor_us = 0
        self._cursor_rem_us = 0
        self._first_ts = None
        self._has_played = False
        # A stale cooldown stamp would suppress the first re-anchor of the
        # next stream (loop time keeps running across streams).
        self._last_reanchor_loop = 0
        self._last_consume_loop = None
        self._pending_reanchor_ts = None
        self._starve_since_loop = None
        self._last_backlog_log_us = 0
        # The next stream may target a different device: re-anchor the DAC
        # clock mapping instead of reusing the previous DAC's drift ratio.
        self._dac_loop_samples = []
        self._dac_loop_ratio = 1.0

    def reset_stream_state(self) -> None:
        """Drop buffered audio and timeline state; keep the PortAudio stream.

        Called when a new Sendspin stream starts (track change, or a silent
        MA reconnect that never delivered a stream end): the old stream's
        cursor, anchor timestamp and queue must not leak into the new
        timeline (that stale anchor is what made the skew march in the
        field). Same resets as stop(), minus touching the open stream and
        the DAC clock mapping (same device keeps playing).
        """
        self._drain()
        self._leftover = None
        self._cursor_us = 0
        self._cursor_rem_us = 0
        self._first_ts = None
        self._has_played = False
        self._last_reanchor_loop = 0
        self._last_consume_loop = None
        self._pending_reanchor_ts = None
        self._starve_since_loop = None
        self._last_backlog_log_us = 0

    def enqueue(self, server_timestamp_us: int, data: bytes) -> None:
        """Queue a PCM chunk (any thread)."""
        if not self._started or self._stream is None:
            return
        if self._first_ts is None:
            self._first_ts = server_timestamp_us
            # NOTE: the cursor lives in the LOCAL loop-clock domain; it is
            # anchored in the callback via compute_play_time(first_ts).
            # Never seed it with the raw server timestamp (epoch µs) or the
            # reported skew becomes a ~2 billion ms garbage value.
        # Starvation recovery: playback already started but the consumer has
        # been idle for a while (the queue ran dry - e.g. after a mid-stream
        # MA reconnect). The cursor is stranded in the past while fresh
        # chunks are scheduled near *now*; re-anchor on the PortAudio thread
        # so playback resumes at the live edge instead of staying silent.
        if (
            self._has_played
            and self._pending_reanchor_ts is None
            and self._last_consume_loop is not None
        ):
            now = self._now_us()
            if now - self._last_consume_loop > self._STARVED_RESTART_IDLE_US:
                self._pending_reanchor_ts = server_timestamp_us
                logger.warning(
                    "SyncAudioPlayer: consumer idle for %.1f s - "
                    "re-anchoring cursor to fresh chunk (starvation recovery)",
                    (now - self._last_consume_loop) / 1e6,
                )
        self._queue.put((server_timestamp_us, data))
        dropped = False
        while self._queue.qsize() > self._QUEUE_CAP:
            try:
                self._queue.get_nowait()
                dropped = True
            except queue.Empty:
                break
        if dropped:
            self._log_backlog()

    def _log_backlog(self) -> None:
        """Rate-limited WARNING when chunks are dropped for queue overflow."""
        try:
            now = self._now_us()
        except Exception:
            return
        if now - self._last_backlog_log_us < self._BACKLOG_LOG_INTERVAL_US:
            return
        self._last_backlog_log_us = now
        logger.warning(
            "SyncAudioPlayer: backlog full (%d chunks), dropping oldest - "
            "consumer is slower than the stream",
            self._QUEUE_CAP,
        )

    def is_ready(self) -> bool:
        return self._started and self._stream is not None

    # ------------------------------------------------------------ callback

    def _audio_callback(self, outdata, frames, time_info, status) -> None:
        """PortAudio callback: write PCM when the server timeline is due."""
        # Default: silence for this block
        outdata[:] = b"\x00" * len(outdata)
        if time_info is None or getattr(time_info, "outputBufferDacTime", None) is None:
            return
        loop_us = self._dac_to_loop_us(time_info.outputBufferDacTime)
        # Starvation recovery (flag set by enqueue on the websocket thread):
        # re-anchor the stranded cursor to the audio that just arrived.
        if self._pending_reanchor_ts is not None:
            self._first_ts = self._pending_reanchor_ts
            self._pending_reanchor_ts = None
            target = self._pending_play_at()
            if target is not None:
                self._cursor_us = target
            self._last_reanchor_loop = loop_us
            logger.info(
                "SyncAudioPlayer: starvation recovery applied - cursor "
                "re-anchored to fresh chunk"
            )
        if status and getattr(status, "output_underrun", False):
            # Re-cursor to the audio we are actually about to play, not to
            # the stream-start timestamp (stale after reconnects).
            target = self._pending_play_at()
            if target is not None:
                self._cursor_us = target
                logger.debug("SyncAudioPlayer: underrun, re-cursor")

        # Startup gate: wait until enough chunks are buffered to absorb jitter
        if not self._has_played:
            if self._queue.qsize() < self._MIN_CHUNKS_TO_START:
                self._notify_skew(loop_us)
                return
            if self._first_ts is not None:
                self._cursor_us = self._compute_play_time(self._first_ts)
            self._has_played = True
            self._last_reanchor_loop = loop_us
            logger.info("SyncAudioPlayer: starting after %d buffered chunks", self._queue.qsize())

        # Underflow guard: keep consuming while there is any audio
        if not self._queue.empty() or self._leftover is not None:
            self._consume(outdata, frames, loop_us)

        self._log_starvation(loop_us)
        self._apply_correction(loop_us)
        self._notify_skew(loop_us)

    def _log_starvation(self, loop_us: int) -> None:
        """Rate-limited WARNING while nothing is pending (playing silence)."""
        if not self._has_played:
            return
        if self._queue.empty() and self._leftover is None:
            if self._starve_since_loop is None:
                self._starve_since_loop = loop_us
                logger.warning(
                    "SyncAudioPlayer: starved - no audio pending, playing silence"
                )
            elif loop_us - self._starve_since_loop > self._STARVE_LOG_INTERVAL_US:
                self._starve_since_loop = loop_us
                logger.warning(
                    "SyncAudioPlayer: still starved (no audio for 5 s+)"
                )
        else:
            self._starve_since_loop = None

    def _consume(self, outdata, frames: int, loop_us: int) -> None:
        """Copy as many due samples as possible into the output buffer."""
        out_pos = 0
        samples_needed = frames
        while samples_needed > 0:
            # 1) Finish a partial chunk left over from the previous callback.
            if self._leftover is not None:
                _ts, data = self._leftover
                chunk_samples = len(data) // _BYTES_PER_FRAME
                take = min(chunk_samples, samples_needed)
                take_bytes = take * _BYTES_PER_FRAME
                outdata[out_pos : out_pos + take_bytes] = data[:take_bytes]
                out_pos += take_bytes
                samples_needed -= take
                self._advance_cursor(take)
                if take < chunk_samples:
                    # Still more in this chunk; buffer is full for this call.
                    self._leftover = (_ts, data[take_bytes:])
                    return
                self._leftover = None
                continue
            # 2) Pull the next queued chunk. Peek first so future-scheduled
            #    chunks stay queued until their play instant arrives.
            if self._queue.empty():
                break
            ts, data = self._queue.queue[0]
            play_at_us = self._compute_play_time(ts)
            if play_at_us > loop_us:
                break  # not due yet - the rest stays silence
            self._queue.get_nowait()
            chunk_samples = len(data) // _BYTES_PER_FRAME
            take = min(chunk_samples, samples_needed)
            take_bytes = take * _BYTES_PER_FRAME
            outdata[out_pos : out_pos + take_bytes] = data[:take_bytes]
            out_pos += take_bytes
            samples_needed -= take
            self._advance_cursor(take)
            if take < chunk_samples:
                self._leftover = (ts, data[take_bytes:])
        if out_pos > 0:
            self._last_consume_loop = loop_us
        # remainder stays silence (already zeroed)

    def _advance_cursor(self, samples: int) -> None:
        """Advance the loop-clock cursor by exactly `samples` frames.

        1e6/48000 = 20.833... us per sample; integer division truncates to 20,
        which drifts ~40 ms per second - keep the sub-µs remainder.
        """
        self._cursor_rem_us += samples * 1_000_000
        whole_us = self._cursor_rem_us // SAMPLE_RATE
        self._cursor_us += whole_us
        self._cursor_rem_us -= whole_us * SAMPLE_RATE

    # -------------------------------------------------------------- clock map

    def _dac_to_loop_us(self, dac_sec: float) -> int:
        """Map DAC clock seconds onto the loop clock (calibrated ratio).

        The first callback anchors the mapping immediately (DAC moment == the
        loop time observed right now); later callbacks refine the drift ratio
        from the accumulated sample pairs.
        """
        now_loop = self._now_us()
        if not self._dac_loop_samples:
            # Anchor now: at this loop instant, the DAC clock reads dac_sec.
            self._dac_loop_samples = [(dac_sec, float(now_loop))]
            return now_loop
        t0, l0 = self._dac_loop_samples[0]
        mapped = l0 + (dac_sec - t0) * self._dac_loop_ratio * 1_000_000
        # Refine: track the newest pair to follow ratio drift over time.
        t_last, l_last = self._dac_loop_samples[-1]
        if dac_sec - t_last > 0.05:  # every ~50 ms of DAC progress
            r = (now_loop - l_last) / ((dac_sec - t_last) * 1_000_000)
            if 0.999 <= r <= 1.001:
                self._dac_loop_ratio = r
            self._dac_loop_samples.append((dac_sec, float(now_loop)))
            if len(self._dac_loop_samples) > 64:
                self._dac_loop_samples = self._dac_loop_samples[-32:]
        return int(mapped)

    # ------------------------------------------------------------- correction

    def _pending_play_at(self) -> Optional[int]:
        """Loop-clock play instant of the next audio we would consume.

        Prefers the partial-chunk tail, then the queue head. Returns None
        when nothing is pending (queue empty): there is no audio position to
        align to, so callers skip the reset instead of anchoring to a stale
        timestamp.
        """
        if self._leftover is not None:
            return self._compute_play_time(self._leftover[0])
        try:
            ts = self._queue.queue[0][0]
        except IndexError:
            return None
        return self._compute_play_time(ts)

    def _apply_correction(self, loop_us: int) -> None:
        """Re-anchor the cursor to the pending audio when skew runs away.

        The cursor only moves by consuming audio. When it departs from the
        pending audio by more than the threshold (stalled stream, mid-track
        reconnect, clock shift), reset it to the next chunk's scheduled play
        instant - bounded by a cooldown so a persistently wrong timeline
        cannot spam resets. No gradual nudging: moving the cursor without
        consuming audio decouples it from the real playback position, and
        combined with a stale re-anchor target it marched the reported skew
        backwards forever (-473 ms per 5 s window in the field).
        """
        if self._first_ts is None:
            return
        err = self._cursor_us - loop_us
        if abs(err) <= self._REANCHOR_THRESHOLD_US:
            return
        now = self._now_us()
        if now - self._last_reanchor_loop <= self._REANCHOR_COOLDOWN_US:
            return
        target = self._pending_play_at()
        if target is None:
            # Nothing pending: no meaningful position to align to. Leaving
            # the cursor alone (instead of anchoring to the stale
            # stream-start ts) avoids injecting the stream's whole age as a
            # fake skew; the starvation log makes the silence visible.
            return
        self._cursor_us = target
        self._last_reanchor_loop = now
        logger.info(
            "SyncAudioPlayer: re-anchored to pending audio (skew %d ms)", err // 1000
        )

    # --------------------------------------------------------------- report

    def _notify_skew(self, loop_us: int) -> None:
        """Report bounded skew (cursor vs DAC moment), ms.

        Only after playback started: before that the cursor is unanchored
        (0), and skew would read as the whole machine uptime in negative ms.
        """
        if not self._has_played or self._stream is None:
            return
        self._frames_since_report += 1
        if self._frames_since_report < 16:
            return
        self._frames_since_report = 0
        skew_ms = int((self._cursor_us - loop_us) // 1000)
        if self._on_skew:
            try:
                self._on_skew(skew_ms, self._is_synced())
            except Exception as e:
                logger.debug(f"Skew callback error: {e}")

    def _drain(self) -> None:
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
