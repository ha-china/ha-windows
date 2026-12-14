# Home Assistant Windows Client

A Windows client that emulates an ESPHome device for seamless Home Assistant integration. Enables voice assistant, system monitoring, remote control, and more.

> **🐍 Built with Python** - This project is developed entirely in Python, making it easy to migrate to macOS or Linux. Most of the code is cross-platform, only a few Windows-specific modules (like `pycaw` for audio control) need to be replaced with platform-specific alternatives.

> **📝 Early Stage** - This is still an early version. If you have feature requests, please submit them in the [Issues](https://github.com/ha-china/ha-windows/issues). I will evaluate each request based on exe size impact and system performance, and gradually add features.

## ✨ Features

### 🎤 Voice Assistant
- **Wake Word Detection**: Multiple wake words supported (Okay Nabu, Hey Jarvis, Alexa, etc.)
- **Global Hotkey**: Set keyboard shortcuts to trigger voice input (e.g., Ctrl+Alt+V)
- **Voice Recognition**: Process voice commands through Home Assistant's Assist
- **TTS Playback**: Play voice responses from Home Assistant
- **Conversation Bubbles**: Colored popup near the tray showing what you said (blue) and the assistant reply (green)

### 🔊 Sendspin Player
- **Music Assistant Streaming**: Receive audio from Music Assistant via the Sendspin protocol and play it on Windows
- **Auto-discovery**: Music Assistant finds the PC automatically over the network
- **Volume Control**: Adjust Windows master volume from Music Assistant

### 📊 System Monitoring Sensors

**Entity count by privilege level (typical desktop with NVIDIA GPU):**

| Category | Normal | Admin or PawnIO |
|---|---|---|
| System sensors (psutil) | 15 | 15 |
| Disk sensors (per drive × 2) | 4–8 | 4–8 |
| NVIDIA GPU (NVML) | 6 | 6 |
| CPU Core Load (per core) | 8 | 8 |
| GPU clocks / voltage / hotspot | 4 | 4 |
| CPU Temperature / Power | — | 2 |
| Motherboard / Fan / Voltage | — | 3–8 |
| Controls (buttons, switches, media) | 7 | 7 |
| **Total (approx.)** | **44–48** | **48–58** |

*Install PawnIO: `winget install PawnIO` (one-time, then run normally).*

**Always available (psutil):**
| Entity | Type | Unit |
|---|---|---|
| CPU Usage | Sensor | % |
| Memory Usage | Sensor | % |
| Memory Free | Sensor | GB |
| Disk Usage (per drive) | Sensor | % |
| Disk Free (per drive) | Sensor | GB |
| IP Address | Text Sensor | — |
| Network Upload | Sensor | GB (total) |
| Network Download | Sensor | GB (total) |
| Boot Time | Text Sensor | — |
| Uptime | Sensor | h |
| Process Count | Sensor | — |
| Process RSS | Sensor | MB |
| Process Threads | Sensor | — |
| Version | Text Sensor | — |

**Conditional (available when detected):**
| Entity | Type | Condition |
|---|---|---|
| Battery Level | Sensor | Laptop with battery |
| Battery Status | Text Sensor | Laptop with battery |
| Process Handles | Sensor | Windows |
| Process GDI Objects | Sensor | Windows |
| Process USER Objects | Sensor | Windows |

**NVIDIA GPU (NVML, hidden on non-NVIDIA):**
| Entity | Type | Unit |
|---|---|---|
| GPU Name | Text Sensor | — |
| GPU Temperature | Sensor | °C |
| GPU Usage | Sensor | % |
| GPU Memory Usage | Sensor | % |
| GPU Memory Used | Sensor | GB |
| GPU Power | Sensor | W |

**LibreHardwareMonitor (no admin needed):**
| Entity | Type | Unit |
|---|---|---|
| CPU Core #1~N Load | Sensor | % |
| CPU Total Load | Sensor | % |
| CPU Core Max Load | Sensor | % |
| GPU Clock | Sensor | MHz |
| GPU Memory Clock | Sensor | MHz |
| GPU Hot Spot | Sensor | °C |
| GPU Core Voltage | Sensor | V |

**Extra with admin rights or [PawnIO driver](https://github.com/namazso/PawnIO.Setup):**
`winget install PawnIO` (one-time, then run normally)
| Entity | Type | Unit |
|---|---|---|
| CPU Temperature | Sensor | °C |
| CPU Power | Sensor | W |
| Motherboard Temperature | Sensor | °C |
| Fan Speed | Sensor | RPM |
| Voltage Rails | Sensor | V |

**Controls exposed to Home Assistant:**
| Entity | Type | Purpose |
|---|---|---|
| Media Player | Media Player | TTS, audio playback |
| Microphone Mute | Switch | Mute/unmute mic |
| Thinking Sound | Switch | Toggle processing sound |
| Shutdown | Button | Shut down PC |
| Restart | Button | Restart PC |
| Voice Input Hotkey | Text Sensor | Show current hotkey |

### 🎮 Remote Control Buttons
- **Shutdown** - Shutdown the computer
- **Restart** - Restart the computer

### 🔧 Services
Call these services from Home Assistant:

#### Notification Services
- **notify** - Display Windows toast notification
  ```yaml
  service: esphome.my_pc_notify
  data:
    title: "Title"
    message: "Message content"
  ```

- **notify_with_image** - Display notification with image
  ```yaml
  service: esphome.my_pc_notify_with_image
  data:
    title: "Motion Detected"
    message: "Front door camera"
    image_url: "http://your-ha:8123/api/camera_proxy/camera.front_door"
  ```

#### System Control Services
- **run_command** - Run a whitelisted executable (notepad, calc, explorer, cmd, etc.). Only pre-approved command names are accepted for safety.
  ```yaml
  service: esphome.my_pc_run_command
  data:
    command: "notepad"
  ```

- **open_url** - Open URL in browser
  ```yaml
  service: esphome.my_pc_open_url
  data:
    url: "https://www.home-assistant.io"
  ```

- **set_volume** - Set system volume (0-100)
  ```yaml
  service: esphome.my_pc_set_volume
  data:
    volume: 50
  ```

#### Media Control Services
- **media_play_pause** - Play/Pause
- **media_next** - Next track
- **media_previous** - Previous track

#### Voice Control Services
- **set_voice_input_hotkey** - Set global hotkey for voice input
  ```yaml
  service: esphome.my_pc_set_voice_input_hotkey
  data:
    hotkey: "ctrl+alt+v"
  ```

### 🎵 Media Player
The client exposes a media player entity that can:
- Play TTS (Text-to-Speech) announcements
- Play audio from URLs
- Control playback (play/pause/stop)

Use Home Assistant's `media_player.play_media` or `tts.speak` service to play audio.

**Optional: Install VLC for streaming support**

For long audio (music), install [VLC media player](https://www.videolan.org/vlc/) to enable true streaming playback. Without VLC, remote audio is downloaded to a temporary file before playback.

### 🔊 Sendspin Player
The client runs a Sendspin receiver (player `HA Windows`), which Music Assistant discovers automatically and can stream music to:
- Player appears in Music Assistant as a protocol player
- Music Assistant streams PCM 16-bit / 48 kHz / stereo audio to the PC
- Volume and mute are controlled from Music Assistant
- Toggle on/off and connection status in the tray menu

## 📥 Installation

### Option 1: Download Executable (Recommended)
1. Download `HomeAssistantWindows.exe` from [Releases](https://github.com/ha-china/ha-windows/releases)
2. Run the executable
3. The client will appear in your system tray

### Option 2: Run from Source
```bash
# Clone repository
git clone https://github.com/ha-china/ha-windows.git
cd ha-windows

# Install dependencies
pip install -r requirements.txt

# Run
python -m src
```

## 🔧 Setup in Home Assistant

The client is automatically discovered by Home Assistant via mDNS:

1. Go to **Settings** > **Devices & Services**
2. You should see a new ESPHome device discovered
3. Click **Configure** to add it

Or add manually:
1. Go to **Settings** > **Devices & Services** > **Add Integration**
2. Search for **ESPHome**
3. Enter the device IP and port (default: 6053)

## 💡 Usage

### System Tray
- **Right-click**: Show menu with:
  - **Status** - Device status dialog
  - **Mute Microphone** - Toggle mic mute
  - **Show Conversation Bubbles** - Toggle STT/TTS popups
  - **Sendspin Player** - Connection status + enable/disable
  - **Mini Player** - Toggle the floating mini player shown while Music Assistant streams music (track title/artist, play/pause, prev/next, stop, volume)
  - **Microphone** - Select the recording device
  - **About** - About dialog
  - **Quit** - Exit the app

### Global Hotkey
- Set a keyboard shortcut to quickly trigger voice input
- Press the hotkey to start voice recognition
- Useful for hands-free voice control
- Configure using the `set_voice_input_hotkey` service

### Voice Assistant
Say the wake word (default: "Okay Nabu") to activate voice assistant, or use your configured global hotkey for push-to-talk.

### Local Event Stream (for custom overlays)
Start the app with `--event-port PORT` (for example `HomeAssistantWindows.exe --event-port 6054`) to stream voice assistant events to local programs, such as a custom on-screen overlay. It is off by default.

- Listens on `127.0.0.1` only, so nothing is exposed to the network
- Newline-delimited JSON over TCP, UTF-8, one object per line
- Read-only: anything a client sends is ignored; any number of clients can connect
- Each client first gets a `hello` with the current phase, then live events

Every message has `v` (protocol version, currently `1`), `type` and `ts` (Unix time):

| `type` | Fields | When |
|---|---|---|
| `hello` | `device`, `version`, `protocol`, `phase` | On connect |
| `phase` | `phase`: `idle`, `listening`, `thinking`, `replying`, `error`, `not_ready` | Pipeline state changes |
| `wake_word` | `phrase` | A wake word was detected |
| `stt` | `text` | What the user said |
| `tts` | `text` | The assistant's reply |
| `announce` | `text` | An announcement from Home Assistant |
| `info` | `code`, `text` | For example `stt-no-text-recognized` |
| `error` | `code`, `message` | A pipeline error |

```text
{"v": 1, "type": "wake_word", "ts": 1760900000.123, "phrase": "Okay Nabu"}
{"v": 1, "type": "stt", "ts": 1760900002.456, "text": "turn on the office lights"}
{"v": 1, "type": "tts", "ts": 1760900003.789, "text": "Turned on the office lights."}
```

Ignore unknown types and fields so new ones can be added without breaking clients. To replace the built-in popups with your own overlay, untick **Show Conversation Bubbles** in the tray menu.

## 🎯 Wake Words

Available wake words:
- Okay Nabu (default)
- Hey Jarvis
- Alexa
- Hey Mycroft
- Hey Home Assistant
- Okay Computer
- Hey Luna
- Choo Choo Homie
- Hey Rhasspy

Configure wake word in Home Assistant's ESPHome device settings.

### Custom Wake Word Models

You can place custom wake word models in the user data directory:

```text
Windows: C:\Users\<username>\AppData\Local\HomeAssistantWindows\WakeWordModels\
  MicroWakeWord\
  OpenWakeWord\
```

Current behavior:
- `MicroWakeWord` is used for MicroWakeWord-style models
- `OpenWakeWord` is used for OpenWakeWord-style models
- Invalid or corrupted models are skipped automatically and do not crash the app
- If a custom model ID matches a built-in model ID, the custom one overrides the built-in one

#### MicroWakeWord structure

```text
WakeWordModels/
  MicroWakeWord/
    my_wakeword.json
    my_wakeword.tflite
```

#### OpenWakeWord structure

```text
WakeWordModels/
  OpenWakeWord/
    alexa_v0.1.json
    alexa_v0.1.tflite
```

Notes:
- The JSON filename without `.json` becomes the model ID
- The `model` field must point to a file in the same directory
- For examples, see `src/wakewords/okay_nabu.json` and `src/wakewords/openWakeWord/hey_rhasspy_v0.1.json`

## 📝 Automation Examples

### Send Notification
```yaml
automation:
  - alias: "PC Notification Test"
    trigger:
      - platform: state
        entity_id: binary_sensor.front_door
        to: "on"
    action:
      - service: esphome.my_pc_notify
        data:
          title: "Doorbell"
          message: "Someone is at the door"
```

### Notification with Camera Snapshot
```yaml
automation:
  - alias: "Front Door Motion Alert"
    trigger:
      - platform: state
        entity_id: binary_sensor.front_door_motion
        to: "on"
    action:
      - service: esphome.my_pc_notify_with_image
        data:
          title: "Motion Detected"
          message: "Front door camera"
          image_url: "http://homeassistant.local:8123/api/camera_proxy/camera.front_door"
```

### Remote Shutdown
```yaml
automation:
  - alias: "Auto Shutdown at Night"
    trigger:
      - platform: time
        at: "23:00:00"
    action:
      - service: button.press
        target:
          entity_id: button.my_pc_shutdown
```

### Execute Command
```yaml
automation:
  - alias: "Open Notepad"
    trigger:
      - platform: state
        entity_id: input_boolean.open_notepad
        to: "on"
    action:
      - service: esphome.my_pc_run_command
        data:
          command: "notepad"
```

### Control Volume
```yaml
automation:
  - alias: "Lower Volume at Night"
    trigger:
      - platform: time
        at: "22:00:00"
    action:
      - service: esphome.my_pc_set_volume
        data:
          volume: 30
```

### Set Voice Input Hotkey
```yaml
automation:
  - alias: "Set Voice Hotkey on Startup"
    trigger:
      - platform: homeassistant
        event: start
    action:
      - service: esphome.my_pc_set_voice_input_hotkey
        data:
          hotkey: "ctrl+alt+v"
```

## 🛠️ Development

### Build from Source
```bash
# Install dependencies
pip install -r requirements.txt

# Build executable
python setup.py --build

# Output in dist/HomeAssistantWindows.exe
```

### Run Tests
```bash
pytest tests/
```

## 📋 System Requirements

- Windows 10/11
- Python 3.12+ (if running from source)
- Microphone (for voice assistant)
- Network connection to Home Assistant

## 📝 Notes

- **Only need device monitoring?** This app is a full voice satellite + media player. If all you want is to see PC sensors (CPU, memory, temperatures, battery, ...) in Home Assistant, consider [System Bridge](https://system-bridge.timmo.dev/) instead - it is a lightweight, dedicated bridge for exactly that.

## 🤝 Contributing

Contributions are welcome! Feel free to submit a Pull Request.

## � License

MIT License

## 🙏 Acknowledgments

- [linux-voice-assistant](https://github.com/OHF-Voice/linux-voice-assistant) - Voice assistant protocol implementation reference
- [ESPHome](https://esphome.io/) - API protocol and Home Assistant integration
- [Home Assistant](https://www.home-assistant.io/) - Smart home platform
