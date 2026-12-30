# LuvLink for Home Assistant

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/integration)
[![Validate with HACS](https://github.com/RobDemandt/ha-luvlink/actions/workflows/hacs.yaml/badge.svg)](https://github.com/RobDemandt/ha-luvlink/actions/workflows/hacs.yaml)
[![Validate with Hassfest](https://github.com/RobDemandt/ha-luvlink/actions/workflows/hassfest.yaml/badge.svg)](https://github.com/RobDemandt/ha-luvlink/actions/workflows/hassfest.yaml)
[![Run Tests](https://github.com/RobDemandt/ha-luvlink/actions/workflows/tests.yaml/badge.svg)](https://github.com/RobDemandt/ha-luvlink/actions/workflows/tests.yaml)
[![Donate via PayPal](https://img.shields.io/badge/Donate-PayPal-00457C?logo=paypal&logoColor=white)](https://www.paypal.com/donate/?business=BZZYWAA958PNE&no_recurring=1&item_name=Home+Assistant+LuvLink+Integration+Work&currency_code=EUR)

A custom [Home Assistant](https://www.home-assistant.io/) integration for **LuvLink Friendship Lamps** (installable via HACS). Detect when your lamp or group receives a signal, see who sent it and which Secret Color meaning was triggered, and trigger your lamp or group directly from Home Assistant dashboards and automations.

> **Disclaimer:** This is an unofficial, community-maintained integration and is not affiliated with, endorsed by, or supported by LuvLink / Dig8tal Pty Ltd.

---

## Features

- **UI Setup & Re-Authentication:** Configure directly in Home Assistant with your LuvLink mobile app email and password. Only the API session token is stored—your password is never saved.
- **Detect Incoming Signals:**
  - Fires a Home Assistant `event` entity (`group_signal` or `lamp_signal`) every time a new trigger occurs, with sender name, Secret Color meaning, hue/RGB/hex color, raw description, and timestamp.
  - Exposes group sensors for `Last signal`, `Last sender`, and `Last triggered`.
  - Optional real-time Socket.IO listener accelerates refreshes alongside configurable cloud polling.
- **Trigger Lamps & Groups from Home Assistant:**
  - Automatically creates one-tap **`button` entities** for every Secret Color configured in your LuvLink app (for example, *"Send Love you!"*, *"Send Miss you!"*).
  - Exposes a color-wheel **`light` entity** for each lamp you own (triggers only your own lamp so Home Assistant light scenes never accidentally flash someone else's lamp).
  - Provides **`luvlink.send_group_signal`** and **`luvlink.send_lamp_signal`** actions for rich automations.
- **Lamp Connectivity & Diagnostics:**
  - Per-lamp diagnostic sensors for cloud-reported `Online` status (debounced against brief reconnect flaps), `Default color`, `Firmware version`, `Brightness`, `Fadeout time`, and `Last seen`.

---

## Requirements

- Home Assistant **2024.12.0** or newer.
- A LuvLink account with **email and password** sign-in and at least one configured lamp/group in the LuvLink mobile app.
- Internet access from Home Assistant (LuvLink lamps communicate exclusively via LuvLink's cloud backend).

---

## Installation

### Option 1: HACS (Recommended)

LuvLink is available directly in the official **HACS** store.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=RobDemandt&repository=ha-luvlink&category=integration)

Or install it manually from HACS:

1. Open **HACS** in Home Assistant.
2. Search for **LuvLink** and select it.
3. Click **Download**.
4. **Restart Home Assistant**.

### Option 2: HACS Custom Repository (Backup)

If you prefer to pull directly from this GitHub repository (for example, if the HACS store catalog hasn't refreshed yet):

1. Open **HACS** in Home Assistant.
2. Click the **three-dots menu** (top right) → **Custom repositories**.
3. Enter:
   - **Repository:** `https://github.com/RobDemandt/ha-luvlink`
   - **Category:** `Integration`
4. Click **Add**.
5. Search for **LuvLink** in HACS and click **Download**.
6. **Restart Home Assistant**.

### Option 3: Manual Installation

1. Download the latest release from [GitHub Releases](https://github.com/RobDemandt/ha-luvlink/releases).
2. Copy the `custom_components/luvlink` folder into your Home Assistant `config/custom_components/luvlink` directory.
3. **Restart Home Assistant**.

---

## Configuration

1. In Home Assistant, go to **Settings → Devices & Services → Add Integration**.
2. Search for **LuvLink**.
3. Enter your LuvLink **Email** and **Password** and click **Submit**.
4. Your LuvLink groups and lamps will automatically appear as devices under the LuvLink integration.

### Options

Click **Configure** on the LuvLink integration card to adjust:

| Option | Default | Description |
|---|---|---|
| **Polling interval (seconds)** | `30` | How often Home Assistant polls LuvLink for status and new signals (`10`–`300` seconds). |
| **Enable real-time Socket.IO listener** | `On` | Keeps a lightweight WebSocket open to LuvLink to trigger immediate refreshes when a tracked lamp emits an event. |

---

## Entities Created

### Per Group Device

| Platform | Entity | Description |
|---|---|---|
| `event` | **Last signal** | Fires `group_signal` or `lamp_signal` on every new trigger. Attributes include `sender`, `secret_color`, `description`, `hue`, `saturation`, `rgb_color`, `hex_color`, `event_id`, `group_id`, `group_name`, and `timestamp`. |
| `sensor` | **Last signal** | Displays the latest Secret Color label (or `#RRGGBB` hex color if no Secret Color matches) with full signal metadata in attributes. |
| `sensor` | **Last sender** | First name of the person who triggered the latest signal. |
| `sensor` | **Last triggered** | Timestamp of the most recent signal. |
| `button` | **Send `<Secret Color>`** | One button per configured Secret Color in the group. Pressing sends that Secret Color to the entire group. |

### Per Lamp Device

| Platform | Entity | Category | Description |
|---|---|---|---|
| `light` | *(Lamp Name)* | Primary *(owned lamps only)* | Color-wheel control that triggers **only this individual lamp** (does not trigger other lamps in the group). Remains available regardless of LuvLink's cloud `isOnline` flag. |
| `binary_sensor` | **Online** | Diagnostic | Debounced cloud-reported online status (`connectivity`, 90-second grace window to suppress brief reconnect flaps). Exposes the raw `cloud_is_online` flag in attributes. |
| `sensor` | **Default color** | Diagnostic | The lamp's configured default hex color (with `hue`, `saturation`, and `rgb_color` attributes). |
| `sensor` | **Firmware version** | Diagnostic | Firmware version reported by the lamp. |
| `sensor` | **Brightness** | Diagnostic *(owned lamps only)* | Configured lamp brightness percentage. |
| `sensor` | **Fadeout time** | Diagnostic *(owned lamps only)* | Configured auto-fadeout duration in minutes. |
| `sensor` | **Last seen** | Diagnostic *(owned lamps only)* | Last cloud telemetry timestamp reported by the lamp (updated on lamp check-in or settings sync, not on every signal). |

---

## Actions (Services)

### `luvlink.send_group_signal`

Trigger all lamps in a LuvLink group. Provide **one** of `secret_color`, `rgb_color`, or `color`.

| Field | Required | Description |
|---|---|---|
| `group_id` | Optional | Group topic ID (optional if your account has only one group). |
| `secret_color` | Optional | Exact name of a configured Secret Color (case-insensitive), e.g. `"Love you!"`. Automatically uses its color and description. |
| `rgb_color` | Optional | RGB color list `[R, G, B]`, e.g. `[255, 0, 128]`. |
| `color` | Optional | Raw LuvLink 8-bit HSV hue (`0`–`255`). |
| `saturation` | Optional | Raw LuvLink saturation (`0`–`255`, default `255`). |
| `description` | Optional | Custom label shown in LuvLink notification history. |
| `pattern` | Optional | LuvLink pattern ID (default `1`). |

### `luvlink.send_lamp_signal`

Trigger a single LuvLink lamp without triggering the rest of the group.

| Field | Required | Description |
|---|---|---|
| `lamp_id` | Optional | Numeric LuvLink lamp ID (optional if you only own one lamp). |
| `rgb_color` | Optional | RGB color list `[R, G, B]`. |
| `color` | Optional | Raw LuvLink 8-bit HSV hue (`0`–`255`). Defaults to the lamp's configured default color if omitted. |
| `saturation` | Optional | Raw LuvLink saturation (`0`–`255`, default `255`). |
| `pattern` | Optional | LuvLink pattern ID (default `1`). |

---

## Automation Examples

### 1. Send a mobile notification when someone else triggers your group

```yaml
alias: LuvLink incoming signal notification
mode: queued
trigger:
  - trigger: state
    entity_id: event.my_group_last_signal
condition:
  - condition: template
    value_template: >
      {{ trigger.to_state.attributes.sender is defined
         and trigger.to_state.attributes.sender != 'Alice' }}
action:
  - action: notify.mobile_app_my_phone
    data:
      title: "LuvLink from {{ trigger.to_state.attributes.sender }}"
      message: >
        {{ trigger.to_state.attributes.secret_color
           or trigger.to_state.attributes.description }}
```

### 2. Sync a smart bulb in your room to match the incoming LuvLink color

```yaml
alias: Mirror LuvLink color to desk lamp
trigger:
  - trigger: state
    entity_id: event.my_group_last_signal
action:
  - action: light.turn_on
    target:
      entity_id: light.desk_lamp
    data:
      rgb_color: "{{ trigger.to_state.attributes.rgb_color }}"
```

### 3. Send a Secret Color to your group when you arrive home

```yaml
alias: Send LuvLink signal when arriving home
trigger:
  - trigger: state
    entity_id: person.alice
    to: home
action:
  - action: luvlink.send_group_signal
    data:
      secret_color: "Thinking of you!"
```

### 4. Flash only your own LuvLink lamp as a Home Assistant alert

```yaml
alias: Alert via own LuvLink lamp
trigger:
  - trigger: state
    entity_id: binary_sensor.front_door
    to: "on"
action:
  - action: luvlink.send_lamp_signal
    data:
      rgb_color: [0, 180, 255]
```

---

## Troubleshooting & Limitations

- **Cloud-only:** LuvLink lamps do not expose a local API on your LAN; this integration communicates with `https://app.luvlink.com`.
- **Lamp shows offline even though it still works:** LuvLink's cloud `isOnline` flag can occasionally get stuck at `false` after a brief Wi-Fi or MQTT reconnect even while the lamp stays connected and sends/receives signals normally. The `light` entity and signal actions remain available regardless of `isOnline`, and the `Online` binary sensor is a debounced diagnostic indicator. Power-cycling the lamp for 15–30 seconds usually resets LuvLink's cloud flag. If you want local Wi-Fi reachability monitoring for your own lamp, use Home Assistant's built-in Ping or router `device_tracker` integration.
- **Turning a lamp "off":** LuvLink does not provide a remote power-off command—lamps automatically fade out after their configured fadeout duration. Turning off the Home Assistant `light` entity only clears its optimistic "on" state locally.
- **Historical events on startup:** On Home Assistant restart, the integration seeds its baseline from the latest existing event ID so old signals are **not** re-fired as new automation triggers.
- **New Secret Colors:** If you add or rename Secret Colors in the LuvLink mobile app, reload the LuvLink integration in Home Assistant to create/update the corresponding `button` entities.
- **Sign in with Apple / Google:** Only email + password LuvLink accounts are currently supported.
- **Diagnostics:** If you open a GitHub issue, please attach the integration diagnostics (**Settings → Devices & Services → LuvLink → Download diagnostics**). Sensitive fields (email, token, MAC, Wi-Fi name, location, sender names) are automatically redacted.

---

## Support

If you find this integration helpful and would like to support its development, donations via PayPal are greatly appreciated:

[![Donate with PayPal](https://www.paypalobjects.com/en_US/i/btn/btn_donateCC_LG.gif)](https://www.paypal.com/donate/?business=BZZYWAA958PNE&no_recurring=1&item_name=Home+Assistant+LuvLink+Integration+Work&currency_code=EUR)

---

## License

MIT — see [LICENSE](LICENSE).
