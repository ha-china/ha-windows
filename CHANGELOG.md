# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachallg.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.6.0] - 2026-12-24

### Added
- Windows media keys control the Sendspin player (issue #22): the app now registers a System Media Transport Controls (SMTC) session, so keyboard/headset play-pause/stop/next/previous keys and the Windows media flyout drive Music Assistant playback. The system media overlay shows track title/artist/artwork and progress. Media keys are released whenever Music Assistant disconnects, and a new "Media Keys" toggle lives in the tray's Sendspin Player submenu (`smtc_enabled` preference, on by default). New dependency: `winrt-Windows.Media` (+ `winrt-Windows.Media.Interop`); the feature degrades to a no-op when the projections are unavailable.
- "Continue Conversation" switch (HA device switch entity + tray menu toggle, off by default): after each reply/announcement the microphone reopens automatically and the pipeline restarts without the wake word. HA-requested continuations behave as before; a manual "stop" always wins over the preference.

### Fixed
- Home Assistant reconnected in a ~15s loop after the firmware-version pin: with native API 1.19 (ESPHome 2026.11.x) HA fetches device capabilities via `DeviceCapabilitiesRequest` instead of the legacy DeviceInfo fields. The emulator never answered, so HA hit its 10s response timeout, disconnected and retried forever. `DeviceCapabilitiesResponse` is now sent with the same voice-assistant feature flags as `DeviceInfoResponse`.
- The simulated ESPHome firmware version is pinned to the current stable core (2026.11.3) instead of probing `aioesphomeapi.__version__` (an attribute that does not exist); the native-API version advertised in the Hello response was raised to 1.19 to match real 2026.11.x firmware.
- Sendspin audio stalled with a growing negative drift (about -473ms per 5s) after Music Assistant silently reconnected mid-playback: the sync player now re-anchors against audio still queued for playback (`_pending_play_at`), skips re-anchoring while the queue is empty, recovers from idle-with-stale-timeline states, and reuses of a live player reset the stream state. SendspinTimeFilter/nudge dead code removed.

### Removed
- Tray-hidden (sensors-only) mode (issue #11) and every piece of its machinery: the "Hide Tray Icon" tray menu item, the HA "Tray Icon" switch entity (`src/sensors/tray_icon_switch.py`, key 701), the `tray_icon_hidden` preference, the `_remote_features_enabled` gating (VA/Sendspin/remote commands are now always available) and the tray-icon visibility plumbing. A setup that hides the icon only to watch device sensors is better served by [System Bridge](https://system-bridge.timmo.dev/) - see the README "Notes".

## [1.5.0] - 2026-10-27

### Added
- Opt-in local event stream for custom overlays: `--event-port PORT` streams voice assistant events (phase changes, wake word, recognized speech, reply text, announcements, errors) as newline-delimited JSON on `127.0.0.1:PORT`. Read-only, local only, off by default. Documented in the README under "Local Event Stream" (PR #15).
- New `src/core/event_stream.py` and `tests/test_event_stream.py`.
- The global hotkey now cancels the current TTS / timer-ring playback instead of starting a new conversation while something is playing (issue #17).

### Fixed
- Saying "stop" now actually interrupts playback (issue #17): the bundled `stop` model was never loaded into `state.stop_word`, so the whole stop-word chain stayed dead and the audio callback never ran the detector. It is now armed at startup, mirroring linux-voice-assistant.
- A manual stop can no longer be undone by late pipeline events: `RUN_END` resets `_tts_played`, so a `TTS_END` still in flight re-played the just-stopped audio, and a continue-conversation pipeline immediately re-opened the microphone - the speaker tail came back as a phantom follow-up. `stop()` now marks the run as manually stopped (same guard semantics as linux-voice-assistant's `_pipeline_active`).
- Music Assistant (Sendspin) playback ignored the selected output device on interfaces whose WASAPI side rejects the 48 kHz stream (e.g. RME fixed-rate output pairs, issue #16): the device open now falls back to the same device on MME - where the Windows mixer resamples - before giving up and using the system default.
- VLC output-device switching is now logged at INFO/WARNING level so device-routing problems are visible in user logs (diagnosing the monitor-audio crash report, issue #16).

### Removed
- Dead `src/voice/vad.py` (webrtcvad): unreferenced since wake-word gating moved to the bundled microWakeWord VAD model. The `webrtcvad-wheels` dependency and its packaging hooks are gone.

## [1.4.3] - 2026-10-13

### Fixed
- Reverted the aiosendspin 10.x client migration (first shipped in 1.4.2): Music Assistant 2.10.x still speaks the 9.x Sendspin protocol, so the 10.0.0 client hello was rejected - MA connected and dropped the connection within milliseconds, leaving the player unusable in MA. Back on the 9.x API with `aiosendspin` pinned to `>=9.1.1,<10.0.0`; the migration lands again once Music Assistant ships 10.x protocol support.

## [1.4.2] - 2026-10-13

### Fixed
- Wake word detection was permanently suppressed whenever Sendspin was enabled: `_is_media_playing` treated `SendspinReceiver.is_playing` as a property, but it is a method - a bound method is always truthy, so the audio callback skipped wake-word processing even when idle (including after a failed receiver start). It is now called; only actual playback pauses detection (PR #14 by @daknightuk, fixes #13).
- Sendspin receiver failed to start against aiosendspin 10.x (`ArtworkChannel.__init__() got an unexpected keyword argument 'media_width'`): the unpinned `aiosendspin>=9.1.1` requirement silently pulled the breaking 10.0.0 rewrite. Migrated the client to the 10.x API - artwork channels passed directly (`width`/`height` fields), `static_delay_ms` renamed to `output_delay_ms`, volume/mute commands declared via `state_supported_commands`, and pairing codes delivered through the new `pairing_code_display` out-channel (shows the grouped form, e.g. `123-456`). `requirements.txt` now pins `aiosendspin>=10.0.0,<11.0.0` so future majors cannot break installs unnoticed.

## [1.4.1] - 2026-10-10

### Added
- Wake word sensitivity slider: a new "Wake Word Sensitivity" number entity (0.0-1.0, HA slider) adjusts how eagerly the wake word triggers; the value applies to all active wake word detectors immediately and persists across restarts.
- New `src/sensors/wake_word_sensitivity_number.py` number entity and detector runtime `set_sensitivity` in `src/voice/wake_word.py`.
- VAD gating of wake word activations (mirrors ESPHome's `micro_wake_word` `vad` option): the bundled `vad.tflite` model (from esphome/micro-wake-word-models, Apache-2.0) runs alongside the wake word models and rejects activations when no speech activity is detected, cutting false wakes from fans, music and other non-speech noise.
- Wake word detection now pauses while media plays through the speakers (media player or Sendspin), same as during TTS playback - previously music picked up by the microphone kept the detectors running.

### Changed
- Sensitivity → probability cutoff mapping recalibrated to match the Home Assistant Voice PE device scale, so the same slider value behaves the same on both: sensitivity 0 keeps each model's manifest cutoff (e.g. okay_nabu 0.85, hey_jarvis 0.97), sensitivity 1 lands on Voice PE's FAPH-tested "Very sensitive" floors (0.56/0.83/0.93), linear in between (default 0.5 ≈ "Moderately sensitive"). Replaces the previous `cutoff = 1 - sensitivity` formula whose default was far more trigger-happy than any Voice PE tier (root cause of easy false wakes). OpenWakeWord models anchor at their previous 0.5 threshold with a floor of 0.35.

## [1.4.0] - 2026-09-12

### Added
- Tray-hidden (sensors-only) mode (issue #11): the tray menu can hide the icon; while hidden only device-status sensors are reported, and the voice assistant, Sendspin and remote commands (media player, buttons, services, microphone-mute/thinking-sound switches) are all unloaded. A "Hide Icon" switch in the HA device Controls section is the single restore entry - toggling it performs the unload/load. The preference persists across restarts.
- New `src/sensors/tray_icon_switch.py` tray icon switch entity

### Fixed
- Voice assistant muting: a late `RUN_END` from the previous pipeline run (HA aborts the old run first after hide/show reconnects) cleared the streaming flag of the fresh conversation, dropping all its audio. Speech boundaries `VAD_END`/`STT_END` are now the authoritative stop points.
- Three tray-hidden restore defects: `_event_loop` was only assigned during wake word setup, so every callback was dropped when starting hidden; `_schedule` now uses `create_task` when already on the event loop thread; pystray's default setup unconditionally showed the icon - a custom setup now honors the hidden intent.
- Phase repaint after HA reconnect no longer resurrects a hidden tray icon (`_replace_icon` is suppressed while hidden).
- Inverted switch semantics made hiding a no-op and bounced the state back; the switch state now maps directly to the hidden flag. Tray Icon switch key 700→701 forces HA to recreate the entity so it lands in Controls instead of Configuration.
- `output_device` preference was missing from `save/load_preferences`, so the output device selection was never persisted.

### Removed
- Screenshot button: the command was never registered in the CommandExecutor, so pressing it only hit the whitelist rejection - dead feature.

## [1.3.0] - 2026-09-09

### Added
- Audio output device selection (issue #12): new "Audio Output" tray submenu (alongside the microphone picker) that switches pygame (TTS/announcements), VLC (music streaming) and Sendspin together; the selection persists and is restored at startup.
- New `src/core/audio_output.py`: output device enumeration (WASAPI-first, deduplicated), name resolution, pygame mixer re-init (unknown devices fall back to the system default) and pycaw render-endpoint ID lookup for VLC mmdevice switching.
- Sendspin hot switching: switching the output device during playback takes effect immediately (the stream is rebuilt and the DAC clock mapping re-anchored); a failed device open falls back to the system default without interrupting playback.
- About dialog redesign: borderless dark rounded card matching the pairing dialog / mini player design language, anti-aliased accent badge, accent-colored version, clickable GitHub link, pill close button, draggable and Esc to close.

### Fixed
- Sendspin output device switching had no effect during playback: the hot switch did not update `player.device`, so every restart reopened the old device. Device name resolution now prefers WASAPI (previously it could hit the MME/DirectSound duplicate) and the actually opened device is logged.

## [1.2.0] - 2026-09-04

### Fixed
- SyncAudioPlayer: fixed `SAMPLE_RATE` undefined in PortAudio callback (NameError crashed audio, could take down the receiver → no mDNS → MA couldn't discover); fixed partial-chunk overwriting the next queued frame; fixed `_dac_to_loop_us` double-call polluting clock calibration
- tk UI threads (mini player / pairing dialog / conversation bubble): `ensure()` now checks thread liveness, `_poll()` wraps all ticks in try/except so the after-loop never dies silently (was the root cause of mini player disappearing); dead threads now auto-restart on next `show()`
- `_on_stream_start`/`_on_stream_end`: wrapped `_start_player()`/`_stop_playback()` in try/except so a player failure no longer blocks the playing-state callback (mini player now always shows)
- Sendspin receiver start: retries up to 6 times (2s interval) when port 8928 is busy, instead of silently entering a zombie state on immediate restart
- Single-instance lock via named mutex (`Global\HomeAssistantWindows-SingleInstance`): prevents port-8928 races on quick relaunch; on conflict shows a bilingual dialog (force-kill stale process or abort), kills by command-line/EXE path (never kills unrelated `python.exe`)
- i18n `_detect_system_language`: now actually detects the Windows user locale via `GetUserDefaultLocaleName` instead of forcing `en_US`; `--language` defaults to auto-detect

### Added
- Sendspin pairing PIN popup (tkinter, dark theme, matches mini player position): large 54pt PIN on tinted card, click-to-copy to clipboard, auto-hides on pairing completion
- PSK mismatch detection: 3 consecutive handshake failures + existing pairing record → re-pair confirmation dialog; `reset_pairing()` clears the pairing store
- CI artifacts retention reduced to 7 days

## [1.1.0] - 2026-09-02

### Changed
- Upgraded all dependencies to latest stable: aiosendspin 6.0.5 -> 9.1.1 (new Noise-encrypted pairing, persistent client Identity, time-synchronized playback), aioesphomeapi -> 46.3.0, zeroconf -> 0.151.3, pygame 2.6.1, pymicro-wakeword 2.4.1, Pillow 12.3.0, sounddevice 0.5.6

### Added
- Sendspin time-synchronized audio playback: chunks are scheduled at the exact client time via the shared clock, eliminating the buffer-induced audio/UI lag
- Persistent client identity and pairing store (restarts keep the same Music Assistant player and pairing)

## [1.0.0] - 2026-08-26


First stable release. The Windows satellite is feature-complete for daily use:
voice assistant with wake words, Sendspin music streaming with a fully themed
mini player, HA hardware sensors, notifications and remote command execution.

### Changed
- Mini player accent colors now always derive from the artwork (no fallback) -
  every track recolors the player, including gray covers (warm/cool tint)

### Fixed
- Track changes sometimes left the play button / progress fill in the previous
  track's color
- Play/pause state lagging seconds behind the user's own button presses

## [0.10.0] - 2026-08-26

### Added
- Mini player visual redesign ("ambient glass"): blurred album art backdrop, rounded transparent window, anti-aliased circular controls, ink-centered glyphs, progress bar with adjacent time labels
- Dynamic color theming: buttons, slider tracks and accent color (play button / progress fill / lyric) are derived from each track's artwork - every track recolors the player
- Optimistic playback state: play/pause/stop button presses update the UI instantly instead of waiting seconds for the next metadata push

### Fixed
- Launch no longer mutes the PC: Music Assistant's replayed (possibly stale) volume/mute state is ignored while nothing is playing, and the real system volume/mute is reported at connect
- Mini player artwork/duration/volume arriving before the window existed were silently dropped (now cached and re-applied on show)

## [0.9.0] - 2026-08-26

### Added
- Sendspin mini player: floating always-on-top window with album artwork, synced lyrics (LRCLIB), progress bar, play/pause/prev/next/stop controls, volume slider and mute toggle
- Tray menu: mini player and Sendspin toggles grouped under a Sendspin submenu
- "Run as administrator" tray action (self-relaunch with elevation)
- Tests for service entity dispatch, command whitelist behavior, update version comparison and media volume clamping

### Fixed
- HA media services (media_play_pause/next/previous) silently failing due to invalid "media:" prefix in command dispatch
- Tray Sendspin toggle silently failing (asyncio task scheduled from the tray thread without a running event loop)
- `notify` command referencing the unpackaged win10toast backend; now uses windows_toasts
- Volume feedback loop: slider drag is debounced (250 ms) and reported volume no longer reads back the live system value
- Device identity file corruption now backs up the file instead of silently regenerating (prevents HA device drift)
- Preferences writes are lock-protected and atomic (temp file + replace), safe across tray/audio/event-loop threads
- Graceful shutdown waits for cleanup to finish (8 s watchdog) instead of a fixed 1 s force-exit race
- Wake word set iteration no longer races against concurrent mutation from the audio thread

### Changed
- Version metadata unified: installer.nsi accepts build-time PRODUCT_VERSION injection; CI validates pyproject/__init__/nsi/version_info/CHANGELOG consistency
- Installer kills a running instance before upgrading; uninstall removes only app-owned files plus both legacy autostart registry values
- PyInstaller spec slimmed: removed duplicated data/binary collection, unused submodules (PIL/pygame/vlc extras) and src source-tree duplication
- mDNS broadcast reports the real application version instead of hardcoded 1.0.0

## [0.8.0] - 2026-08-15

### Added
- NVIDIA GPU monitoring via NVML: GPU name, temperature, core utilization, VRAM usage/used, power (auto-hidden on non-NVIDIA systems)
- Hardware monitoring via LibreHardwareMonitor: CPU core loads, GPU clocks/hotspot/voltage, plus CPU temperature/power, motherboard temps, fans, voltages when PawnIO driver is installed
- `get_hardware_identity()` shared function for consistent SMBIOS data across ESPHome device info card and Sendspin

### Fixed
- Hardware sensor single hardware update failure no longer causes all sensors to be lost
- Removed redundant LHW sensors (memory, GPU temperature, GPU power) that duplicate psutil/NVML sources
- LHW sensors now use stable entity keys derived from object_id, preventing HA unique ID duplication errors on restart

### Changed
- psutil upgraded from 5.9.6 to 7.2.2 (bug fixes, performance improvements)
- Sendspin device info switched from PowerShell subprocess to direct winreg SMBIOS read (eliminates console flash on startup)
- New dependencies: nvidia-ml-py, HardwareMonitor

## [0.7.2] - 2026-08-15

### Changed
- Sendspin device info switched from PowerShell subprocess to direct winreg SMBIOS read (eliminates console flash on startup)

## [0.7.1] - 2026-08-15

### Added
- Sendspin connection status updates in tray menu (real-time connected/disconnected)

### Fixed
- Single-file EXE startup failure: disabled UPX compression (caused "Failed to load Python DLL") and removed numpy submodule excludes (broke numpy 2.x init)
- Unified spec_common.py for both one-file and one-dir builds to prevent config drift

## [0.7.0] - 2026-08-14

### Added
- Sendspin audio receiver: stream audio from Music Assistant to Windows via Sendspin protocol (PCM 16-bit 48 kHz stereo, no av dependency)
- Conversation bubbles: custom colored tkinter popup for STT/TTS content (blue/green/gray), with tray toggle and transparency support

### Changed
- Tray menu bilingual for all items (About, Unknown, dialog buttons)

## [0.6.3] - 2026-08-14

### Added
- Microphone mute switch (tray + ESPHome sync)
- AI bilingual changelog in release workflow

### Changed
- Replaced windows_toasts with conversation bubbles for voice assistant text display

## [0.6.2] - 2026-08-06

### Added
- Microphone selection in tray menu (choose recording device)

## [0.6.1] - 2026-08-03

### Fixed
- Restored pygame as audio playback backend

## [0.6.0] - 2026-07-30

### Added
- Tray icon status indicator (color changes by phase: idle/idle, recording/connecting/error)
- ESPHome phase callback for voice assistant state tracking
- Native tkinter dialogs replacing PySide6 (EXE size reduced from 146MB to 57MB)
- Support for workflow_dispatch trigger on release detection

### Changed
- Replaced shell notifications with Shell_NotifyIconW for reliable tray updates
- Removed floating mic button and related code
- Updated aioesphomeapi to >=45.7.0
- ESPHome version auto-read from aioesphomeapi.__version__
- Removed macOS cross-platform code (Windows-only focus)

### Fixed
- Tray icon not updating (uID mismatch, Shell_NotifyIconW return value check)
- Replying phase color too close to idle (changed to bright pink)
- VLC lazy loading to avoid hang on systems without VLC
- Sound recording AssertionError (soundcard 0.4.5 bug, locked to compatible version)
- tkinter dialog not appearing on repeated clicks

### Fixed
- Clean up partially initialized mDNS resources immediately when zeroconf registration fails.
- Periodically recreate the mDNS broadcaster during long-running sessions to release cached zeroconf state.

## [0.5.1] - 2026-04-10

### Fixed
- Fixed startup crashes caused by wake word type annotations being evaluated before `AvailableWakeWord` was imported.
- Fixed cleanup crashes when startup failed before the system tray icon was created.

## [0.5.0] - 2026-04-10

### Improved
- Bundled `pyopen_wakeword` runtime assets into both portable and installer builds so packaged Windows releases can initialize OpenWakeWord models correctly.
- Deduplicated public wake words by phrase and prefer MicroWakeWord models when both wake word engines provide the same phrase.
- Replaced autogenerated GitHub release notes with a release summary that lists pull request numbers, titles, links, and a short description for each PR since the previous release.

## [0.4.9] - 2026-04-10

### Improved
- Split the internal `stop` interrupt model from the public wake word configuration flow so Home Assistant no longer shows it as a selectable wake word.
- Made remote audio downloads cancellable during pygame fallback playback so interrupted TTS and announcements stop releasing temp files and network resources sooner.
- Added diagnostic process sensors for RSS memory, thread count, handle count, GDI object count, and USER object count to help investigate long-run Windows memory and resource leaks.

## [0.4.8] - 2026-03-18

### Added
- Added a `Thinking Sound` config switch entity and bundled a default processing sound from the reference project.

### Improved
- Synced more ESPHome device metadata so Home Assistant receives richer device information.
- Improved the media player entity with fuller feature flags, better mute/unmute behavior, and persistent volume handling.
- Added support for playing a short processing sound during voice assistant intent handling when enabled.

## [0.4.7] - 2026-03-18

### Fixed
- Fixed ESPHome entity key collisions that could prevent entity definitions and state updates from refreshing correctly in Home Assistant.
- Added periodic ESPHome state updates after subscription so system sensors continue to refresh instead of only reporting once.
- Adjusted CPU usage sampling for periodic reporting so the Home Assistant CPU usage graph shows more reliable values.

## [0.4.6] - 2026-03-18

### Improved
- ESPHome and mDNS device identity now use a persistent MAC stored in the user data directory instead of depending on the runtime network environment.

## [0.4.5] - 2026-03-18

### Added
- Added user-managed wake word model directories under the app data folder for both `MicroWakeWord` and `OpenWakeWord` models.

### Improved
- Updated wake word discovery to load built-in and user-provided MicroWakeWord and OpenWakeWord models together.
- Invalid, missing, or corrupted wake word model files are now skipped safely instead of crashing the app.
- Documented the custom wake word model directory structure in the README.

## [0.4.4] - 2026-03-18

### Fixed
- Reduced long-run memory growth during remote audio playback by using temp-file backed playback instead of loading full responses into memory.
- Added a hard limit for the ESPHome protocol receive buffer to avoid unbounded memory growth on malformed or stalled input.
- Reworked global hotkey registration to clean up handlers correctly instead of leaving blocked listener threads behind.
- Limited the application log file to a single 5 MB file to prevent unbounded disk usage over time.

## [0.4.0] - 2026-01-27

### Added
- Global hotkey support for voice input trigger
- Set voice input hotkey service (set_voice_input_hotkey)
- Voice input hotkey text sensor for displaying current hotkey
- Floating button visibility preference (saved to user directory)
- Persistent configuration storage in AppData/Local/HomeAssistantWindows
- NSIS installer support with auto-startup option
- Directory mode build for faster startup and installer packages
- Auto-startup management module (src/autostart.py)
- GitHub Actions workflow for building installer packages
- PyInstaller hooks for pygame and soundcard dependencies
- Log file path to user directory (avoiding Program Files permission issues)

### Changed
- Floating button is hidden by default on startup
- Preferences now save to user directory instead of program directory
- Update notification now opens release page instead of direct exe download
- Optimized PyInstaller spec files for better dependency management
- Separated single-file and directory mode builds
- Reduced package size by removing unnecessary dependencies
- Improved audio dependency collection for voice assistant functionality

### Improved
- Configuration persistence across restarts
- Better user experience with customizable hotkeys
- Preferences stored in Windows AppData for better portability

### Fixed
- GUI application configuration (console=False for no black window)
- Tkinter import error (required by customtkinter)
- Zeroconf DNS cache KeyError during async cleanup
- Audio playback issues with comprehensive pygame and vlc imports
- Log file permission error when installed to Program Files
- NSIS installation in CI (switched from Chocolatey to winget)
- NSIS installer script paths and missing file references

## [0.3.3] - 2026-01-24

### Added
- OpenWakeWord support alongside MicroWakeWord
- Enhanced wake word detection with dual detector support
- Support for more wake word models and better accuracy
- CHANGELOG.md for tracking version changes

### Changed
- Updated dependencies to include pyopen-wakeword>=1.0.0
- Refactored WakeWordDetector to support both MicroWakeWord and OpenWakeWord

### Technical Details
- Added OpenWakeWordFeatures extraction and processing
- Improved wake word detection flexibility and accuracy

## [0.3.2] - 2026-01-24

### Added
- Code quality tools configuration (Black, isort, MyPy)
- Development scripts (format, lint, test, run, setup)
- Wake word detection pause during TTS playback

### Changed
- Improved code maintainability and quality with type hints and linting

### Fixed
- Duplicate wake word detection during TTS playback
- Duck/unduck volume control causing audio issues
- Flake8 linting issues: f-string placeholders, unused imports, whitespace
- MyPy type checking issues: Optional types, None checks
- Type hints in audio_recorder and mdns_discovery modules

## [0.3.1] - 2026-01-24

### Added
- Wakeup sound prompt for continue conversation
- Version update checker with Windows notification

### Fixed
- Audio streaming issues with single recorder for wake word and voice assistant
- Repository URL handling

## [0.3.0] - 2026-01-24

### Changed
- Refactored: move non-protocol code out of esphome_protocol.py
- Reduced logging verbosity in models.py

### Fixed
- Excessive logging output
- Audio playback logs changed to DEBUG level

## [0.2.9] - 2026-01-24

### Added
- Version update checker with Windows notification
- Direct exe file download for updates

### Changed
- Update notification to directly download exe file
- Removed unused RELEASES_URL constant

### Fixed
- Repository URL handling

## [0.2.8] - 2026-01-24

### Added
- About menu item in system tray
- About dialog with version and repository information

### Changed
- Improve dialog windows with better UI and i18n support
- Use proper windows instead of notifications for dialogs

### Fixed
- Status dialog implementation
- About dialog implementation

## [0.2.7] - 2026-01-24

### Fixed
- Audio streaming issues: remove call_soon_threadsafe for direct calls

## [0.2.6] - 2026-01-24

### Features
- Voice Assistant with wake word detection
- System monitoring sensors (CPU, memory, disk, battery, network)
- Remote control buttons (shutdown, restart, screenshot)
- Notification services
- Media player with TTS support
- ESPHome protocol integration
- System tray icon with floating mic button

### Services
- notify - Display Windows toast notification
- notify_with_image - Display notification with image
- run_command - Execute CMD command
- open_url - Open URL in browser
- set_volume - Set system volume (0-100)
- media_play_pause - Play/Pause media
- media_next - Next track
- media_previous - Previous track

### Wake Words
- Okay Nabu (default)
- Hey Jarvis
- Alexa
- Hey Home Assistant
- Okay Computer
- Hey Luna
- Hey Mycroft
- Choo Choo Homie
- Stop (to stop playback)
