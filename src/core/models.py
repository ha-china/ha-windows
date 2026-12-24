"""
Shared Data Models

References linux-voice-assistant's models.py
"""

import json
import hashlib
import logging
import os
import platform
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from queue import Queue
from threading import Lock
from typing import TYPE_CHECKING, Dict, List, Optional, Set, Any, Callable, Tuple

# Emulated ESPHome firmware version reported to Home Assistant (device info,
# mDNS TXT record). aioesphomeapi has no __version__ attribute, so there is
# nothing meaningful to derive from it - pin the current stable ESPHome
# release here and bump it when ESPHome ships a new one.
ESPHOME_CORE_VERSION = "2026.11.3"

if TYPE_CHECKING:
    from .esphome_protocol import ESPHomeProtocol

logger = logging.getLogger(__name__)

DEFAULT_MAC_ADDRESS = "00:00:00:00:00:01"
_MAC_ADDRESS_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def get_user_data_dir() -> Path:
    """Get the user data directory for persistent app state."""
    home = Path(os.path.expanduser("~"))
    system = platform.system()

    if system == "Windows":
        return home / "AppData" / "Local" / "HomeAssistantWindows"
    if system == "Darwin":
        return home / "Library" / "Logs" / "HomeAssistantWindows"
    return home / ".local" / "state" / "HomeAssistantWindows"


def _get_device_identity_path() -> Path:
    """Get the persistent device identity file path."""
    return get_user_data_dir() / "device_identity.json"


def _is_valid_mac_address(mac_address: str) -> bool:
    """Validate colon-separated MAC address string."""
    mac = mac_address.strip().lower()
    return bool(_MAC_ADDRESS_RE.fullmatch(mac)) and mac != DEFAULT_MAC_ADDRESS


def _format_mac_address(mac: int) -> str:
    """Format a 48-bit integer as a colon-separated MAC address."""
    return ":".join(f"{(mac >> i) & 0xff:02x}" for i in range(40, -1, -8))


def _get_runtime_mac_address() -> str:
    """Best-effort MAC address from the current runtime environment."""
    try:
        return _format_mac_address(uuid.getnode())
    except Exception:
        return DEFAULT_MAC_ADDRESS


def _generate_persistent_mac_address(device_id: str) -> str:
    """Generate a stable locally administered MAC from a device ID."""
    digest = hashlib.sha256(device_id.encode("utf-8")).digest()
    first_octet = (digest[0] | 0x02) & 0xFE
    mac_bytes = [first_octet, digest[1], digest[2], digest[3], digest[4], digest[5]]
    return ":".join(f"{byte:02x}" for byte in mac_bytes)


def get_device_identity() -> Dict[str, str]:
    """Load or create a persistent device identity."""
    identity_path = _get_device_identity_path()

    try:
        identity_path.parent.mkdir(parents=True, exist_ok=True)
        if identity_path.exists():
            try:
                with open(identity_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError) as e:
                # Preserve the unreadable file so the previous identity can be
                # recovered manually; regenerating changes the HA device.
                backup_path = identity_path.with_suffix(".json.bak")
                logger.error(
                    "Device identity file unreadable (%s). Backing it up to %s "
                    "and generating a NEW identity - restore the backup to keep "
                    "the existing Home Assistant device.",
                    e,
                    backup_path,
                )
                try:
                    shutil.copy2(identity_path, backup_path)
                except Exception as backup_error:
                    logger.error("Failed to back up device identity: %s", backup_error)
                raise

            device_id = str(data.get("device_id", "")).strip()
            mac_address = str(data.get("mac_address", "")).strip().lower()
            if device_id and _is_valid_mac_address(mac_address):
                return {
                    "device_id": device_id,
                    "mac_address": mac_address,
                }

            logger.warning("Invalid device identity file, regenerating: %s", identity_path)
    except Exception as e:
        if not isinstance(e, (json.JSONDecodeError, OSError)):
            logger.warning("Failed to load device identity, regenerating: %s", e)

    device_id = uuid.uuid4().hex
    mac_address = _get_runtime_mac_address()
    if not _is_valid_mac_address(mac_address):
        mac_address = _generate_persistent_mac_address(device_id)

    identity = {
        "device_id": device_id,
        "mac_address": mac_address,
    }

    try:
        with open(identity_path, "w", encoding="utf-8") as f:
            json.dump(identity, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error("Failed to persist device identity: %s", e)

    return identity


def get_mac_address() -> str:
    """Get the persistent ESPHome MAC address."""
    return get_device_identity()["mac_address"]


# pycaw availability flag (lazy import to avoid COM conflicts)
PYCAW_AVAILABLE = None  # Will be set on first use


def _check_pycaw():
    """Check pycaw availability (lazy import)"""
    global PYCAW_AVAILABLE
    if PYCAW_AVAILABLE is None:
        try:
            from pycaw.pycaw import AudioUtilities  # noqa: F401

            PYCAW_AVAILABLE = True
        except (ImportError, OSError) as e:
            PYCAW_AVAILABLE = False
            logger.warning("pycaw not available, duck/unduck will be disabled: %s", e)
    return PYCAW_AVAILABLE


class WakeWordType(str, Enum):
    """Wake word type"""

    MICRO_WAKE_WORD = "micro"
    OPEN_WAKE_WORD = "openWakeWord"


@dataclass
class AvailableWakeWord:
    """Available wake word"""

    id: str
    type: WakeWordType
    wake_word: str
    trained_languages: List[str]
    wake_word_path: Optional[Path] = None

    def load(self) -> Any:
        """Load wake word model"""
        if self.type == WakeWordType.MICRO_WAKE_WORD:
            try:
                from pymicro_wakeword import MicroWakeWord

                return MicroWakeWord.from_config(config_path=self.wake_word_path)
            except ImportError:
                logger.warning("pymicro_wakeword not installed")
                return None
            except Exception as e:
                logger.error(f"Failed to load MicroWakeWord model {self.wake_word_path}: {e}")
                return None

        if self.type == WakeWordType.OPEN_WAKE_WORD:
            try:
                from pyopen_wakeword import OpenWakeWord

                oww_model = OpenWakeWord.from_model(model_path=self.wake_word_path)
                setattr(oww_model, "wake_word", self.wake_word)
                return oww_model
            except ImportError:
                logger.warning("pyopen_wakeword not installed")
                return None
            except Exception as e:
                logger.error(f"Failed to load OpenWakeWord model {self.wake_word_path}: {e}")
                return None

        raise ValueError(f"Unexpected wake word type: {self.type}")


@dataclass
class Preferences:
    """User preferences"""

    active_wake_words: List[str] = field(default_factory=list)
    thinking_sound: int = 0
    volume: Optional[float] = None
    voice_input_hotkey: str = ""
    mic_device: str = ""  # microphone name, "" = system default
    output_device: str = ""  # output device name, "" = system default
    muted: bool = False
    conversation_bubble_enabled: bool = True
    sendspin_enabled: bool = True
    mini_player_enabled: bool = True
    # Register with Windows SMTC so media keys / the system media flyout
    # control the Sendspin player (Music Assistant streaming)
    smtc_enabled: bool = True
    # Wake word sensitivity 0.0-1.0 (higher = easier to trigger); the probability
    # cutoff interpolates linearly from each model's manifest cutoff (0.0) to a
    # Voice PE-calibrated floor (1.0). Default 0.5 ≈ HA Voice PE "Moderately
    # sensitive".
    wake_word_sensitivity: float = 0.5
    # Keep listening after each reply/announcement so the user can speak a
    # follow-up without repeating the wake word
    continue_conversation: bool = False


class WindowsVolumeController:
    """Windows system volume controller (using pycaw)"""

    _instance: Optional["WindowsVolumeController"] = None
    _lock = Lock()
    _init_lock = Lock()

    def __new__(cls) -> "WindowsVolumeController":
        """Singleton pattern"""
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return

        with self._init_lock:
            if self._initialized:
                return
            self._volume_interface: Optional[Any] = None
            self._original_volume: float = 1.0
            self._is_ducked: bool = False
            self._duck_ratio: float = 0.3  # Duck to 30% of original volume
            self._initialized = True

            self._init_volume_interface()

    def _init_volume_interface(self) -> None:
        """Initialize volume interface"""
        if not _check_pycaw():
            logger.warning("pycaw not available, volume control disabled")
            return

        try:
            from pycaw.pycaw import AudioUtilities

            devices = AudioUtilities.GetSpeakers()
            # New pycaw uses EndpointVolume property
            self._volume_interface = devices.EndpointVolume
            logger.debug("Windows volume controller initialized")
        except Exception as e:
            logger.error(f"Failed to initialize volume interface: {e}")
            self._volume_interface = None

    def get_volume(self) -> float:
        """Get current volume (0.0-1.0)"""
        if self._volume_interface is None:
            return 1.0

        try:
            return self._volume_interface.GetMasterVolumeLevelScalar()
        except Exception as e:
            logger.error(f"Failed to get volume: {e}")
            return 1.0

    def set_volume(self, volume: float) -> None:
        """Set volume (0.0-1.0)"""
        if self._volume_interface is None:
            logger.warning("Volume interface not initialized")
            return

        try:
            volume = max(0.0, min(1.0, volume))
            old_volume = self.get_volume()
            self._volume_interface.SetMasterVolumeLevelScalar(volume, None)
            new_volume = self.get_volume()
            logger.debug(f"Volume changed: {old_volume:.2f} -> {new_volume:.2f} (requested: {volume:.2f})")
        except Exception as e:
            logger.error(f"Failed to set volume: {e}")

    def duck(self) -> None:
        """Lower system volume (Duck)"""
        with self._init_lock:
            if self._is_ducked:
                logger.debug("Already ducked, skipping")
                return

            self._original_volume = self.get_volume()
            duck_volume = self._original_volume * self._duck_ratio
            self.set_volume(duck_volume)
            self._is_ducked = True
            logger.debug(f"Ducked: {self._original_volume:.2f} -> {duck_volume:.2f}")

    def unduck(self) -> None:
        """Restore system volume (Unduck)"""
        with self._init_lock:
            if not self._is_ducked:
                logger.debug("Not ducked, skipping unduck")
                return

            self.set_volume(self._original_volume)
            self._is_ducked = False
            logger.debug(f"Unducked: restored to {self._original_volume:.2f}")

    @property
    def is_ducked(self) -> bool:
        return self._is_ducked


# Global volume controller instance
_volume_controller: Optional[WindowsVolumeController] = None
_volume_controller_lock = Lock()


def get_volume_controller() -> WindowsVolumeController:
    """Get global volume controller"""
    global _volume_controller
    if _volume_controller is None:
        with _volume_controller_lock:
            if _volume_controller is None:
                _volume_controller = WindowsVolumeController()
    return _volume_controller


class AudioPlayer:
    """Audio player with optional VLC streaming support"""

    def __init__(self):
        self._volume = 100
        self._is_playing = False
        self._done_callback: Optional[Callable] = None
        self._volume_controller = get_volume_controller()
        self._play_thread: Optional[Any] = None
        self._playback_lock = Lock()
        self._playback_id = 0
        self._temp_file_path: Optional[str] = None

        # Try VLC first (best for streaming, requires VLC installed)
        self._vlc_instance: Optional[Any] = None
        self._vlc_player: Optional[Any] = None
        self._vlc_available = False

        try:
            import vlc

            self._vlc_instance = vlc.Instance("--no-xlib")
            self._vlc_player = self._vlc_instance.media_player_new()
            self._vlc_available = True
            self._apply_vlc_output_device()
            logger.debug("VLC player initialized (streaming supported)")
        except Exception as e:
            logger.debug(f"VLC not available (install VLC for streaming): {e}")

        # Fallback to pygame
        self._pygame_available = False
        try:
            import pygame

            if not pygame.mixer.get_init():
                pygame.mixer.init()
            self._pygame_available = True
            if not self._vlc_available:
                logger.debug("Using pygame for audio (no streaming)")
        except Exception as e:
            logger.warning(f"pygame not available: {e}")

        if not (self._vlc_available or self._pygame_available):
            logger.error(
                "No audio backend available (neither VLC nor pygame) - " "playback and volume control are disabled"
            )

    @property
    def is_playing(self) -> bool:
        if self._vlc_available and self._vlc_player:
            import vlc

            state = self._vlc_player.get_state()
            return state in (vlc.State.Playing, vlc.State.Buffering)
        return self._is_playing

    def play(self, url: str, done_callback: Optional[Callable] = None) -> None:
        """Play audio (true streaming for URLs)"""
        logger.debug(f"Playing: {url}")
        self.stop()

        with self._playback_lock:
            self._playback_id += 1
            playback_id = self._playback_id
            self._is_playing = True
            self._done_callback = done_callback

        if self._vlc_available:
            # VLC handles streaming natively
            self._play_vlc(url, playback_id)
        else:
            # Fallback to pygame in background thread without buffering URL in memory
            self._play_thread = threading.Thread(target=self._play_pygame, args=(url, playback_id), daemon=True)
            self._play_thread.start()

    def _apply_vlc_output_device(self) -> None:
        """Best-effort: route VLC to the user-selected output device (issue #12)."""
        if not (self._vlc_available and self._vlc_player):
            return
        from src.core.audio_output import get_selected_device, resolve_endpoint_id

        name = get_selected_device()
        if not name:
            return
        try:
            endpoint = resolve_endpoint_id(name)
            if endpoint is None:
                logger.info(f"VLC output device endpoint not found: {name}")
                return
            if self._vlc_player.audio_output_device_set("mmdevice", endpoint) == 0:
                logger.info(f"VLC output device: {name}")
            else:
                logger.warning(f"VLC refused output device switch: {name}")
        except Exception as e:
            logger.warning(f"VLC output device switch failed: {e}")

    def _play_vlc(self, url: str, playback_id: int) -> None:
        """Play with VLC (true streaming)"""
        try:
            import vlc

            self._apply_vlc_output_device()
            media = self._vlc_instance.media_new(url)
            self._vlc_player.set_media(media)
            self._vlc_player.audio_set_volume(self._volume)
            self._vlc_player.play()

            logger.debug("VLC streaming started")

            # Monitor playback in background
            def monitor():
                time.sleep(0.5)  # Wait for playback to start
                while True:
                    if not self._is_current_playback(playback_id):
                        return
                    state = self._vlc_player.get_state()
                    if state in (vlc.State.Ended, vlc.State.Stopped, vlc.State.Error):
                        break
                    time.sleep(0.1)
                logger.debug("VLC playback finished")
                self._on_playback_finished(playback_id)

            threading.Thread(target=monitor, daemon=True).start()

        except Exception as e:
            logger.error(f"VLC playback error: {e}")
            self._on_playback_finished(playback_id)

    def _download_to_temp_file(self, url: str, playback_id: int) -> Optional[str]:
        """Download a remote audio file to disk and stop early if playback changes."""
        import urllib.request

        suffix = Path(url.split("?", 1)[0]).suffix or ".audio"
        tmp_path: Optional[str] = None
        cancelled = False

        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp_path = tmp.name
                with urllib.request.urlopen(url, timeout=30) as response:
                    while True:
                        if not self._is_current_playback(playback_id):
                            cancelled = True
                            break

                        chunk = response.read(64 * 1024)
                        if not chunk:
                            break

                        tmp.write(chunk)
        except Exception:
            self._cleanup_temp_file(tmp_path)
            raise

        if cancelled:
            self._cleanup_temp_file(tmp_path)
            return None

        with self._playback_lock:
            old_temp = self._temp_file_path
            self._temp_file_path = tmp_path

        if old_temp and old_temp != tmp_path:
            self._cleanup_temp_file(old_temp)

        return tmp_path

    def _cleanup_temp_file(self, path: Optional[str]) -> None:
        """Delete a temporary playback file if present."""
        if not path:
            return

        try:
            if os.path.exists(path):
                os.unlink(path)
        except Exception as e:
            logger.debug(f"Failed to remove temp audio file {path}: {e}")

    def _play_pygame(self, url: str, playback_id: int) -> None:
        """Play with pygame using file-backed playback for remote URLs."""

        try:
            import pygame

            if url.startswith(("http://", "https://")):
                logger.debug(f"Downloading audio to temp file: {url}")
                local_path = self._download_to_temp_file(url, playback_id)
                if local_path is None:
                    return
                pygame.mixer.music.load(local_path)
            else:
                pygame.mixer.music.load(url)

            pygame.mixer.music.set_volume(self._volume / 100)
            pygame.mixer.music.play()

            while pygame.mixer.music.get_busy():
                if not self._is_current_playback(playback_id):
                    return
                time.sleep(0.1)

            logger.debug("pygame playback finished")

        except Exception as e:
            logger.error(f"pygame playback error: {e}")

        finally:
            self._on_playback_finished(playback_id)

    def _is_current_playback(self, playback_id: int) -> bool:
        """Check whether a playback token still matches the active item."""
        with self._playback_lock:
            return playback_id == self._playback_id

    def stop(self) -> None:
        """Stop playback"""
        logger.debug("Stopping playback")
        with self._playback_lock:
            self._playback_id += 1
            self._done_callback = None
            temp_path = self._temp_file_path
            self._temp_file_path = None
        try:
            if self._vlc_available and self._vlc_player:
                self._vlc_player.stop()
            elif self._pygame_available:
                import pygame

                pygame.mixer.music.stop()
        except Exception as e:
            logger.error(f"Stop error: {e}")
        self._is_playing = False
        self._cleanup_temp_file(temp_path)

    def pause(self) -> None:
        """Pause playback"""
        logger.debug("Pausing playback")
        try:
            if self._vlc_available and self._vlc_player:
                self._vlc_player.pause()
            elif self._pygame_available:
                import pygame

                pygame.mixer.music.pause()
        except Exception as e:
            logger.error(f"Pause error: {e}")
        self._is_playing = False

    def resume(self) -> None:
        """Resume playback"""
        logger.debug("Resuming playback")
        try:
            if self._vlc_available and self._vlc_player:
                self._vlc_player.pause()  # VLC toggle pause
            elif self._pygame_available:
                import pygame

                pygame.mixer.music.unpause()
        except Exception as e:
            logger.error(f"Resume error: {e}")
        self._is_playing = True

    def duck(self) -> None:
        """Lower system volume"""
        self._volume_controller.duck()

    def unduck(self) -> None:
        """Restore system volume"""
        self._volume_controller.unduck()

    def set_volume(self, volume: int) -> None:
        """Set volume (0-100)"""
        self._volume = max(0, min(100, volume))
        try:
            if self._vlc_available and self._vlc_player:
                self._vlc_player.audio_set_volume(self._volume)
            elif self._pygame_available:
                import pygame

                pygame.mixer.music.set_volume(self._volume / 100)
        except Exception as e:
            logger.error(f"Set volume error: {e}")
        logger.debug(f"Volume set to {self._volume}")

    def _on_playback_finished(self, playback_id: int) -> None:
        """Playback finished callback"""
        with self._playback_lock:
            if playback_id != self._playback_id:
                return
            self._is_playing = False
            callback = self._done_callback
            self._done_callback = None
            temp_path = self._temp_file_path
            self._temp_file_path = None

        self._cleanup_temp_file(temp_path)

        if callback:
            try:
                callback()
            except Exception as e:
                logger.error(f"Error in done callback: {e}")


def get_hardware_identity() -> Tuple[str, str]:
    """Return (manufacturer, model) of the local machine.

    Reads SMBIOS data from the registry (no subprocess: spawning powershell
    in a windowed exe flashes a console window); falls back to sensible
    defaults when unavailable. Shared by the ESPHome device info card and
    the Sendspin receiver.
    """
    manufacturer = ""
    model = ""
    try:
        import winreg

        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS")
        try:
            manufacturer = winreg.QueryValueEx(key, "SystemManufacturer")[0].strip()
            model = winreg.QueryValueEx(key, "SystemProductName")[0].strip()
        finally:
            key.Close()
    except Exception as e:
        logger.debug(f"Failed to read device identity: {e}")
    return (manufacturer or "ha-china", model or "Home Assistant Windows")


@dataclass
class ServerState:
    """
    Server state management

    References linux-voice-assistant's ServerState
    """

    name: str
    mac_address: str
    friendly_name: str = ""
    version: str = "unknown"
    esphome_version: str = field(default_factory=lambda: ESPHOME_CORE_VERSION)
    manufacturer: str = "ha-china"
    model: str = "Home Assistant Windows"

    # Audio queue
    audio_queue: "Queue[Optional[bytes]]" = field(default_factory=Queue)

    # Entity list
    entities: List[Any] = field(default_factory=list)

    # Wake words
    available_wake_words: Dict[str, AvailableWakeWord] = field(default_factory=dict)
    wake_words: Dict[str, Any] = field(default_factory=dict)
    active_wake_words: Set[str] = field(default_factory=set)
    stop_word: Optional[Any] = None

    # Audio players
    music_player: AudioPlayer = field(default_factory=AudioPlayer)
    tts_player: AudioPlayer = field(default_factory=AudioPlayer)

    # Sound effects
    wakeup_sound: str = ""
    processing_sound: str = ""
    timer_finished_sound: str = ""

    # Preferences
    preferences: Preferences = field(default_factory=Preferences)
    preferences_path: Path = field(default_factory=lambda: get_user_data_dir() / "preferences.json")
    download_dir: Path = field(default_factory=lambda: Path("downloads"))

    # Entity references
    media_player_entity: Optional[Any] = None
    thinking_sound_entity: Optional[Any] = None
    satellite: Optional["ESPHomeProtocol"] = None

    # Guards shared-state mutation from multiple threads (event loop, tray, audio)
    state_lock: Lock = field(default_factory=Lock)

    # State flags
    wake_words_changed: bool = False
    refractory_seconds: float = 2.0
    thinking_sound_enabled: bool = False
    continue_conversation_enabled: bool = False
    volume: float = 1.0

    def save_preferences(self) -> None:
        """Save preferences (thread-safe, atomic replace)"""
        logger.debug(f"Saving preferences: {self.preferences_path}")
        with self.state_lock:
            try:
                self.preferences_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = self.preferences_path.with_suffix(".json.tmp")
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "active_wake_words": self.preferences.active_wake_words,
                            "thinking_sound": self.preferences.thinking_sound,
                            "volume": self.preferences.volume,
                            "voice_input_hotkey": self.preferences.voice_input_hotkey,
                            "mic_device": self.preferences.mic_device,
                            "output_device": self.preferences.output_device,
                            "muted": self.preferences.muted,
                            "conversation_bubble_enabled": self.preferences.conversation_bubble_enabled,
                            "sendspin_enabled": self.preferences.sendspin_enabled,
                            "mini_player_enabled": self.preferences.mini_player_enabled,
                            "smtc_enabled": self.preferences.smtc_enabled,
                            "wake_word_sensitivity": self.preferences.wake_word_sensitivity,
                            "continue_conversation": self.preferences.continue_conversation,
                        },
                        f,
                        ensure_ascii=False,
                        indent=4,
                    )
                os.replace(tmp_path, self.preferences_path)
            except Exception as e:
                logger.error(f"Failed to save preferences: {e}")

    def load_preferences(self) -> None:
        """Load preferences"""
        if not self.preferences_path.exists():
            return

        from src.voice.wake_word import DEFAULT_WAKE_WORD_SENSITIVITY

        try:
            with open(self.preferences_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.preferences.active_wake_words = data.get("active_wake_words", [])
                self.preferences.thinking_sound = int(data.get("thinking_sound", 0) or 0)
                volume = data.get("volume")
                self.preferences.volume = float(volume) if volume is not None else None
                self.preferences.voice_input_hotkey = data.get("voice_input_hotkey", "")
                self.preferences.mic_device = data.get("mic_device", "")
                self.preferences.output_device = data.get("output_device", "")
                self.preferences.muted = data.get("muted", False)
                self.preferences.conversation_bubble_enabled = data.get("conversation_bubble_enabled", True)
                self.preferences.sendspin_enabled = data.get("sendspin_enabled", True)
                self.preferences.mini_player_enabled = data.get("mini_player_enabled", True)
                self.preferences.smtc_enabled = data.get("smtc_enabled", True)
                self.preferences.continue_conversation = data.get("continue_conversation", False)
                # Clamp to 0.0-1.0 so a corrupt file cannot poison detection
                try:
                    self.preferences.wake_word_sensitivity = max(
                        0.0, min(1.0, float(data.get("wake_word_sensitivity", DEFAULT_WAKE_WORD_SENSITIVITY)))
                    )
                except (TypeError, ValueError):
                    self.preferences.wake_word_sensitivity = DEFAULT_WAKE_WORD_SENSITIVITY

        except Exception as e:
            logger.error(f"Failed to load preferences: {e}")

    def persist_volume(self, volume: float) -> None:
        """Persist normalized media volume (0.0 - 1.0)."""
        clamped_volume = max(0.0, min(1.0, float(volume)))
        if abs(self.volume - clamped_volume) < 0.0001 and self.preferences.volume is not None:
            if abs(self.preferences.volume - clamped_volume) < 0.0001:
                return

        self.volume = clamped_volume
        self.preferences.volume = clamped_volume
        self.save_preferences()


def create_default_state(name: str) -> ServerState:
    """Create default server state"""
    from src.voice.wake_word import load_available_wake_words, DEFAULT_WAKE_WORD_SENSITIVITY

    available_wake_words = load_available_wake_words()

    # Default activate okay_nabu, if not available use the first one
    default_active = set()
    if "okay_nabu" in available_wake_words:
        default_active.add("okay_nabu")
    elif available_wake_words:
        default_active.add(next(iter(available_wake_words.keys())))

    # Sound file paths
    sounds_dir = Path(__file__).parent.parent / "sounds"
    wakeup_sound = ""
    processing_sound = ""
    timer_finished_sound = ""

    wakeup_file = sounds_dir / "wake_word_triggered.flac"
    if wakeup_file.exists():
        wakeup_sound = str(wakeup_file)
        logger.info(f"Loaded wakeup sound: {wakeup_sound}")
    else:
        logger.warning(f"Wakeup sound not found: {wakeup_file}")

    timer_file = sounds_dir / "timer_finished.flac"
    if timer_file.exists():
        timer_finished_sound = str(timer_file)

    # Real hardware identity for the HA device info card
    default_manufacturer, default_model = get_hardware_identity()

    processing_file = sounds_dir / "processing.wav"
    if processing_file.exists():
        processing_sound = str(processing_file)

    state = ServerState(
        name=name,
        mac_address=get_mac_address(),
        friendly_name=name,
        manufacturer=default_manufacturer,
        model=default_model,
        available_wake_words=available_wake_words,
        active_wake_words=default_active,
        wakeup_sound=wakeup_sound,
        processing_sound=processing_sound,
        timer_finished_sound=timer_finished_sound,
    )

    # Load saved preferences
    state.load_preferences()
    if state.preferences.active_wake_words:
        # Use saved wake word settings
        saved_active = set(state.preferences.active_wake_words)
        # Only keep wake words that are still available
        valid_active = saved_active & set(available_wake_words.keys())
        if valid_active:
            state.active_wake_words = valid_active
            logger.info(f"Loaded saved wake word preference: {valid_active}")

    if state.preferences.volume is not None:
        state.volume = max(0.0, min(1.0, state.preferences.volume))
        initial_volume = int(round(state.volume * 100))
        state.music_player.set_volume(initial_volume)
        state.tts_player.set_volume(initial_volume)

    state.thinking_sound_enabled = state.preferences.thinking_sound == 1
    state.continue_conversation_enabled = bool(state.preferences.continue_conversation)

    return state
