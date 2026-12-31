# TronbytAssistant

Display notifications and manage [Tronbyt](https://github.com/tronbyt/server) LED matrix displays directly from Home Assistant.

## Prerequisites

- A running [Tronbyt Server](https://github.com/tronbyt/server) reachable from Home Assistant.
- A **User API key** generated in your Tronbyt server account settings (a single User API key controls all devices on that server and is required for OTA firmware updates).
- At least one Tronbyt display registered on the server.

## Installation

### Home Assistant Marketplace (Recommended)

Starting with **Home Assistant 2026.11**, HACS is built directly into Home Assistant as **Settings → Marketplace**:

1. Open **Settings → Marketplace**.
2. Open the menu (three dots, top right) → **Custom repositories**, and add:
   ```txt
   https://github.com/tronbyt/TronbytAssistant
   ```
   with category **Integration**.
3. Search for **TronbytAssistant**, install it, and restart Home Assistant.

*(On Home Assistant versions prior to 2026.11, install the same custom repository URL via HACS.)*

### Manual

Copy the `custom_components/tronbytassistant` directory into your Home Assistant `/config/custom_components/` folder and restart Home Assistant.

## Configuration

1. Navigate to **Settings → Devices & Services → Add Integration** and search for **TronbytAssistant**.
2. Enter:
   - **Server URL**: Full base URL including `http://` or `https://` (for example, `https://tronbyt.local`).
   - **User API key**: Your Tronbyt User API key.
   - **Verify SSL certificate**: Keep enabled unless your server uses a self-signed certificate.
3. Confirm the flow. The integration fetches `/v0/devices` and automatically creates devices and entities.

To update your server URL, API key, or SSL setting later, use **Reconfigure** or **Configure** on the integration card in **Settings → Devices & Services**. If your API key expires or is revoked, Home Assistant prompts you to re-authenticate automatically.

## Data Updates

TronbytAssistant polls your Tronbyt server locally every **30 seconds** (`local_polling`). Changes triggered from Home Assistant (brightness, schedules, switches, pinned apps) update state immediately without waiting for the next poll. Newly added or removed displays and app installations are picked up automatically on subsequent polls.

## Features

### Entities

Each Tronbyt device exposes the following entities:

- **Brightness** (`light`) — Display brightness (`0–100%`) with last-brightness restoration.
- **Night Mode Brightness** (`light`) — Brightness during night mode.
- **Dim Mode Brightness** (`light`) — Brightness during dim mode.
- **App Cycle Time** (`number`) — Rotation interval in seconds (`1–3600 s`).
- **Night Mode** (`switch`) — Enable or disable night mode.
- **Night Mode Start / End** (`time`) — Night mode schedule.
- **Dim Mode Start** (`time`) — Dim mode start time.
- **Night Mode App** (`select`) — App displayed during night mode.
- **Pinned App** (`select`) — App pinned to the display.
- **Restart** (`button`) — Reboot the device.
- **Firmware** (`update`) — Shows installed and latest stable firmware versions, cached release notes, and triggers OTA updates on supported devices (requires `tronbyt/server` with firmware API support).
- **Beta Firmware** (`update`, disabled by default) — Opt-in prerelease firmware channel.
- **Enable `<App>`** (`switch`, disabled by default) — Toggle individual installed apps in the rotation.
- **Device Firmware Settings** (disabled by default):
  - `switch`: **Skip Display Version**, **AP Mode**, **Prefer IPv6**, **Swap Colors**
  - `select`: **WiFi Power Save** (`Off`, `Minimum`, `Maximum`)
  - `text`: **SSID**, **Image URL**, **Hostname**, **SNTP Server**, **Syslog Address**

### Actions (Services)

#### `tronbytassistant.push`
Push a built-in notification or custom `.star` app to one or more Tronbyt displays.

```yaml
action: tronbytassistant.push
data:
  device_ids:
    - <your_device_id>
  content: coffee
  publishtype: foreground
```

To pass arguments to a custom `.star` app, supply `key=value` pairs (as a list or semicolon-separated string):

```yaml
action: tronbytassistant.push
data:
  device_ids:
    - <your_device_id>
  contenttype: custom
  customcontent: movie_night
  arguments:
    - "time={{ now().strftime('%Y-%m-%dT%H:%M') }}"
    - "title={{ states('input_text.movie_night_movie') }}"
```

#### `tronbytassistant.text`
Render custom text (regular, scrolling, or title + body) with optional font, colors, and emoji.

```yaml
action: tronbytassistant.text
data:
  device_ids:
    - <your_device_id>
  content: "Dinner is ready!"
  titlecontent: "Kitchen"
  color: "#FFFFFF"
  background_color: "#1E3A8A"
  publishtype: foreground
```

#### `tronbytassistant.delete`
Delete a previously pushed installation (identified by its `contentid`) from the rotation on one or more devices.

## Diagnostics & Troubleshooting

- Download redacted diagnostics from **Settings → Devices & Services → TronbytAssistant → Download diagnostics** (API keys, MAC addresses, SSIDs, and internal URLs are automatically redacted).
- If an OTA update fails with a `403` error, verify that you configured a **User API key** rather than a Device API key.
- Check Home Assistant logs (`custom_components.tronbytassistant`) and your Tronbyt server logs for detailed HTTP errors.

## Known Limitations

- Firmware `update` entities require a Tronbyt server release that exposes the `/v0/devices` `firmware` object and `/v0/devices/{id}/ota` endpoint; on older servers, update entities are automatically omitted.
- OTA triggers require a **User API key**; Device API keys cannot initiate firmware updates.

## Removal

1. Navigate to **Settings → Devices & Services → TronbytAssistant**.
2. Click the three-dot menu on the entry and select **Delete**.
3. If desired, remove the repository from **Settings → Marketplace** (or delete `/config/custom_components/tronbytassistant`) and restart Home Assistant.
