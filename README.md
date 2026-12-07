# HHOLOVE for Home Assistant

Add your HHOLOVE / ABRCT Open-Top L1 automatic litter box to Home Assistant. If you use the Tuya Smart app, you can start a clean, change settings, and see activity from one HHOLOVE device page.

## Install HHOLOVE

Use Home Assistant 2026.12.0 or later.

1. Open **Settings → Marketplace** in Home Assistant and choose **Add from link**.
2. Paste `https://github.com/baroldgene/homeassistant-hholove` and choose **Add**. If Home Assistant asks you to connect GitHub, follow the sign-in prompts and return to Marketplace.
3. Open **HHOLOVE** and choose **Install**. If Home Assistant asks for a restart, restart it before continuing. If the setup window opens automatically, you can close it and follow the steps for your app below. [Marketplace installation guide](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

For manual installation, copy `custom_components/hholove` into the `custom_components` folder in your Home Assistant configuration directory, then restart Home Assistant. The integration's `manifest.json` should be inside `custom_components/hholove`.

## Choose how to connect

If the litter box is in **Tuya Smart**, choose one of the two options below. Both use Home Assistant's built-in **Tuya** integration during setup and give you the same HHOLOVE controls. If you use the **HHOLOVE app** instead, follow [HHOLOVE app setup](#hholove-app-setup).

| | Local Control | Cloud via Tuya Smart Control |
| --- | --- | --- |
| How it connects | Home Assistant talks directly to the litter box over your home network. | Home Assistant talks to the litter box through Tuya's online service. |
| What you need | Home Assistant must be able to reach the litter box on your network. HHOLOVE gets the connection key from the built-in Tuya integration. | A Smart Control API key and an internet connection for both Home Assistant and the litter box. |
| When to choose it | Start here if Home Assistant and the litter box are on the same network. Reads and controls can continue during an internet outage while Home Assistant has access to the connection key. | Useful if the litter box is on a guest network or another network that Home Assistant can't reach directly. Tuya outages or an expired key can interrupt updates and controls. |
| How often it updates | Listens for updates from the box and checks every 30 seconds as a fallback. | Listens for updates from Tuya and checks every five minutes as a fallback. |

### Connect Tuya to Home Assistant

Complete this step once for either connection method. If the litter box already appears under **Tuya** in Home Assistant, skip to [Local Control setup](#local-control-setup) or [Cloud setup with Tuya Smart Control](#cloud-setup-with-tuya-smart-control).

1. Open **Tuya Smart** on your phone and confirm you can see your litter box. In the app, go to **Me → Settings** (the gear icon) **→ Account and Security** and find **User Code**.
2. On a computer or another screen, open Home Assistant and go to **Settings → Devices & services → Add integration**. Search for **Tuya** and enter the **User Code**.
3. Use the scanner in Tuya Smart to scan the QR code shown in Home Assistant. Approve the sign-in on your phone and finish setup in Home Assistant. [Home Assistant's Tuya setup guide](https://www.home-assistant.io/integrations/tuya/#configuration)
4. Open **Tuya** under **Devices & services** and check that it lists your litter box. If you just added the box to the app, open the Tuya integration's menu and choose **Reload**.

### Local Control setup

1. In Home Assistant, open **Settings → Devices & services → Add integration** and select **HHOLOVE**.
2. Choose **Local control**. If Home Assistant knows about more than one Open-Top L1, select yours. With one box, HHOLOVE selects it automatically.
3. If HHOLOVE asks for a **Litter box LAN address**, look up the box in your router's connected-device list. Enter its local address, such as `192.168.1.50`, and submit again. If your networks are separated by a firewall, Home Assistant needs access to the litter box on TCP port `6668`.

Keep the built-in Tuya integration configured so HHOLOVE can get the connection key. If HHOLOVE says it couldn't get the key, reload **Tuya** and try again. HHOLOVE's reads and controls use your home network once the connection is set up.

### Cloud setup with Tuya Smart Control

1. Open the Tuya Smart Control page and select **Get API Key**. Follow Tuya's sign-in prompts using the same account that has your litter box. If Tuya shows a QR code, scan it with the Tuya Smart app. Copy the key that starts with `sk-`. Treat it like a password. [Tuya Smart Control](https://tuya.ai/developer)
2. In Home Assistant, open **Settings → Devices & services → Add integration** and select **HHOLOVE**.
3. Choose **Tuya Smart Control API key**. Select your litter box if prompted, paste the key, and submit.

The app's **User Code** signs the built-in Tuya integration in. The `sk-` key is a separate credential that lets HHOLOVE read and control the box through Tuya Smart Control.

### Find your controls

Open **Settings → Devices & services → HHOLOVE** and select your litter box. The **Linked devices** section takes you between the HHOLOVE and Tuya pages. Use the HHOLOVE page for **Clean**, **Empty**, **Refresh data**, status, activity, alarms, and settings such as clumping delay, sleep schedule, child lock, and waste-bin reminders. The **HHOLOVE: Factory reset L1** action requires explicit confirmation.

If a reading looks stale, press **Refresh data**. To switch connection methods, open the HHOLOVE integration's menu and choose **Reconfigure**. Your box can stay paired in Tuya Smart.

If HHOLOVE opens directly to an email and password form, Home Assistant hasn't found a supported L1 under **Tuya** yet. Check the Tuya device list and reload Tuya before trying HHOLOVE setup again.

### What activity is available?

- **Daily visits** uses the count reported by the box when available. A reported zero shows as `0`. Otherwise, HHOLOVE counts saved visits using Home Assistant's time zone. **Average visit duration** uses the device's duration reading as a provisional daily average, with saved visit durations as a fallback. Its attributes show which source was used and how much activity it covers.
- **Visit events** and **Cleaning events** show the last time Home Assistant detected an event. They can show **Unknown** before an event is detected, even when the separate count, duration, or cleaning type already has a value. **Last cleaned** uses timestamped clean completions. A visit picked up by polling shows when Home Assistant saw it. Saved activity survives restarts.
- Both connection methods can collect new activity. For older records, **Reconfigure → History import** can import up to seven days of available reports from a linked Tuya Developer Platform project. This optional step needs a project authorized to read reporting logs. [Tuya project setup guide](https://developer.tuya.com/en/docs/developer/apply-cloud-api-key?id=Kff30z8sv62ah)

The average-duration mapping (DP 106) and the unit of the raw visit weight are still being verified. The integration can miss individual durations when several visits occur between reports.

## HHOLOVE app setup

Use this option for a litter box paired in the **HHOLOVE app**. It reads activity from your HHOLOVE account. The controls described above are available with the Tuya Smart setup.

1. Confirm your litter box appears in the HHOLOVE app.
2. In Home Assistant, open **Settings → Devices & services → Add integration** and select **HHOLOVE**.
3. Choose **HHOLOVE account** if a menu appears. Enter the email and password you use for the HHOLOVE app.

Home Assistant stores those credentials and uses them to reconnect if a session expires. HHOLOVE reads the daily visit count, cloud connectivity, and last completed clean. The first cleaning history check of each day can also look at yesterday, and Home Assistant remembers the last clean it finds across restarts. **Status** is available when the built-in Tuya integration is already reporting state for the same box.

Live checks on one HHOLOVE app-paired L1 verified sign-in, session renewal, daily activity reads, and completed cleaning records. Coverage of visit timestamps, weight units, alarms, and offline transitions is still being verified.

## Offline tests

Run these commands in a Python 3.14 virtual environment.

```sh
python -m pip install pytest-homeassistant-custom-component==0.13.375
python -m pytest -o asyncio_mode=auto --disable-socket --allow-unix-socket tests
```
