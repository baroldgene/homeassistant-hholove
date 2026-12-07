# HHOLOVE Litter Box for Home Assistant

This Home Assistant integration is for the HHOLOVE automatic litter box. It connects over your home network so you can start a clean, change settings, and see activity from one device page.

## Supported HHOLOVE devices

| Brand | Model | Device type |
| --- | --- | --- |
| HHOLOVE / ABRCT | Open-Top L1 | Automatic litter box |

## Install HHOLOVE

Use Home Assistant 2026.12.0 or later.

1. Open **Settings → Marketplace** in Home Assistant and choose **Add from link**.
2. Paste `https://github.com/baroldgene/homeassistant-hholove` and choose **Add**. If Home Assistant asks you to connect GitHub, follow the sign-in prompts and return to Marketplace.
3. Open **HHOLOVE** and choose **Install**. If Home Assistant asks for a restart, restart it before continuing. If the setup window opens automatically, you can close it and connect Tuya first using the steps below. [Marketplace installation guide](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

For manual installation, copy `custom_components/hholove` into the `custom_components` folder in your Home Assistant configuration directory, then restart Home Assistant. The integration's `manifest.json` should be inside `custom_components/hholove`.

## Set up your litter box

### Connect Tuya to Home Assistant

Pair your litter box in the **Tuya Smart** app. If it already appears under **Tuya** in Home Assistant, skip to [Connect HHOLOVE](#connect-hholove).

1. Open **Tuya Smart** on your phone and confirm you can see your litter box. In the app, go to **Me → Settings** (the gear icon) **→ Account and Security** and find **User Code**.
2. On a computer or another screen, open Home Assistant and go to **Settings → Devices & services → Add integration**. Search for **Tuya** and enter the **User Code**.
3. Use the scanner in Tuya Smart to scan the QR code shown in Home Assistant. Approve the sign-in on your phone and finish setup in Home Assistant. [Home Assistant's Tuya setup guide](https://www.home-assistant.io/integrations/tuya/#configuration)
4. Open **Tuya** under **Devices & services** and check that it lists your litter box. If you just added the box to the app, open the Tuya integration's menu and choose **Reload**.

### Connect HHOLOVE

1. In Home Assistant, open **Settings → Devices & services → Add integration** and select **HHOLOVE**.
2. If Home Assistant knows about more than one Open-Top L1, select yours. With one box, HHOLOVE selects it automatically.
3. If HHOLOVE asks for a **Litter box LAN address**, look up the box in your router's connected-device list. Enter its local address, such as `192.168.1.50`, and submit again. If your networks are separated by a firewall, Home Assistant needs access to the litter box on TCP port `6668`.

Keep the built-in Tuya integration configured so HHOLOVE can get the connection key. If HHOLOVE says it couldn't get the key, reload **Tuya** and try again. HHOLOVE listens for updates from the litter box and checks it every 30 seconds as a fallback.

### Find your controls

Open **Settings → Devices & services → HHOLOVE** and select your litter box. The **Linked devices** section takes you between the HHOLOVE and Tuya pages. Use the HHOLOVE page for **Clean**, **Empty**, **Refresh data**, status, activity, alarms, and settings such as clumping delay, sleep schedule, child lock, and waste-bin reminders. The **HHOLOVE: Factory reset L1** action requires explicit confirmation.

If a reading looks stale, press **Refresh data**. To set or update the litter box's local address, open the HHOLOVE integration's menu and choose **Reconfigure**.

If HHOLOVE cannot find your litter box during setup, check that it appears under **Tuya** and reload the Tuya integration before trying again.

### What activity is available?

- **Daily visits** uses the count reported by the box when available. A reported zero shows as `0`. Otherwise, HHOLOVE counts saved visits using Home Assistant's time zone. **Average visit duration** uses the device's duration reading as a provisional daily average, with saved visit durations as a fallback. Its attributes show which source was used and how much activity it covers.
- **Visit events** and **Cleaning events** show the last time Home Assistant detected an event. They can show **Unknown** before an event is detected, even when the separate count, duration, or cleaning type already has a value. **Last cleaned** uses timestamped clean completions. A visit picked up by polling shows when Home Assistant saw it. Saved activity survives restarts.

The average-duration mapping (DP 106) and the unit of the raw visit weight are still being verified. The integration can miss individual durations when several visits occur between reports.

## Offline tests

Run these commands in a Python 3.14 virtual environment.

```sh
python -m pip install pytest-homeassistant-custom-component==0.13.375
python -m pytest -o asyncio_mode=auto --disable-socket --allow-unix-socket tests
```
