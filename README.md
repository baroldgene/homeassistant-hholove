# HHOLOVE for Home Assistant

HHOLOVE is a custom integration for the HHOLOVE / ABRCT Open-Top L1 automatic litter box.

## Set up a Tuya Smart-paired L1

Use Home Assistant 2026.12 or later. Install HHOLOVE through HACS or copy `custom_components/hholove` into your Home Assistant configuration folder, then restart Home Assistant to load the new version.

1. Keep the L1 paired in Tuya Smart and add it to Home Assistant's built-in Tuya integration.
2. In **Settings → Devices & services → Add integration**, select **HHOLOVE**.
3. Choose **Local control** to use the LAN key from the existing Tuya entry. HHOLOVE finds the device automatically when there is one L1. If local discovery cannot reach it, enter its private IPv4 address. Choose **Tuya Smart Control API key** to use the cloud instead, then enter your [Smart Control key](https://tuya.ai/developer).
4. Open the HHOLOVE device page for **Clean**, **Empty**, status, connectivity, alarms, settings, and activity. Home Assistant shows a **Linked devices** link between the HHOLOVE and Tuya device pages. To change connection methods, open the HHOLOVE entry and select **Reconfigure**.

The local connection reads the box directly, listens for LAN reports, and polls every 30 seconds as a fallback. Home Assistant must be able to reach the litter box on TCP port 6668. Smart Control uses Tuya push updates and polls every five minutes as a fallback. Use **Refresh data** on the device page to fetch current readings on demand through the configured connection. Settings include clumping delay, sleep schedule, child lock, kitten mode, indicator, buzzer, automatic homing, and waste-bin reminders. The separate **HHOLOVE: Factory reset L1** action requires explicit confirmation.

**Daily visits** uses the device's current count, including zero, when available. Otherwise it counts saved visits in Home Assistant's configured time zone. **Average visit duration** provisionally treats DP 106 as the device's daily average. It falls back to averaging saved visit durations when the device reading is missing. The `source`, `sample_count`, and `complete_today` attributes describe where the average came from and how much activity it covers. **Reported cleaning type** and **Last visit duration** can display current readings on the first poll. **Last cleaned** uses timestamped automatic and manual cleaning events. Saved activity survives reloads and restarts.

**Cleaning events** and **Visit events** are Home Assistant event entities. Their attributes show the reported cleaning type, visit count, and visit duration when the device supplies those values. HHOLOVE builds visit history from successive DP 115 reports. Event time comes from a timestamped report (`occurred_at`) or a poll that detects new activity (`observed_at`). A rising visit count can record a visit before its duration arrives. If the device reports exactly one visit, its average also gives the duration of that visit.

To import older activity, link your Tuya Smart account to a [Tuya Developer Platform project](https://developer.tuya.com/en/docs/developer/apply-cloud-api-key?id=Kff30z8sv62ah) authorized for report logs. Add the project credentials under **Reconfigure → History import**. HHOLOVE infers the data center when it can. It imports up to seven days of available reports and continues recording new activity. The raw weight is diagnostic until the L1's weight unit is verified.

## Set up a HHOLOVE app-paired L1

1. Pair the L1 with your account in the HHOLOVE app.
2. Install the integration using one of these methods.
   - **HACS** — Open **HACS → ⋮ → Custom repositories**, add `https://github.com/baroldgene/homeassistant-hholove` as an **Integration**, then download **HHOLOVE**.
   - **Manual** — Copy `custom_components/hholove` from this repository into the `custom_components` directory in your Home Assistant configuration folder. The manifest should be at `config/custom_components/hholove/manifest.json`.
3. Restart Home Assistant. Go to **Settings → Devices & services → Add integration**, select **HHOLOVE**, and enter the owner account’s email and password.

Home Assistant stores the email and password in the config entry. If token renewal cannot recover an expired session, the integration signs in once with those credentials. Cloud session tokens are held in memory.

## Entities and verified scope

- **Daily visit count** uses the per-device total reported by the feed. A count of zero is valid. A missing count appears as unknown.
- **Cloud connectivity** shows connected for `online` and disconnected for `offline`. Other values appear as unknown. The visit and connectivity entities become unavailable when the activity feed fails.
- **Last cleaned** is the time of the latest completed cleaning found in day history. It checks yesterday when the first successful history read for a local day has no completed cleaning, and preserves the latest known time across empty days and restarts. On a fresh install, it starts unknown if neither day has a completed cleaning. A day-history failure makes this sensor unavailable independently of the visit and connectivity entities.
- **Status** shows `idle`, `clumping`, `cleaning`, `emptying`, `sleep`, or `cat_inside` from data point 108 in the Android app’s XIAOYI profile. It uses updates from Home Assistant’s Tuya integration when that integration is already receiving updates for the same box. Without that source, Status is unknown.

Live checks on one paired L1 verified login, token renewal, daily feed reads, and completed cleaning records in day history. Nonzero visit counts, visit timestamps, weight units, alarm meanings, offline transitions, sustained polling, and use alongside the phone app still need verification. The Android app uses Tuya device updates for live cleaner state.

## Offline tests

Run these commands in a Python 3.14 virtual environment.

```sh
python -m pip install pytest-homeassistant-custom-component==0.13.375
python -m pytest -o asyncio_mode=auto --disable-socket --allow-unix-socket tests
```
