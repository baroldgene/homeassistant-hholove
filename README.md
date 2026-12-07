# HHOLOVE for Home Assistant

HHOLOVE is a custom integration for the HHOLOVE / ABRCT Open-Top L1 automatic litter box. Every 10 minutes it reads the global HHOLOVE cloud activity feed once per account and the day history for each box, using Home Assistant’s configured time zone.

## Install and set up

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

Live checks on one paired L1 verified login, token renewal, daily feed reads, and completed cleaning records in day history. Nonzero visit counts, visit timestamps, weight units, alarm meanings, offline transitions, sustained polling, and use alongside the phone app still need verification. The Android app uses Tuya device updates for live cleaner state. An authorized live-state or push feed for the paired L1 has yet to be verified.

## Offline tests

Run these commands in a Python 3.14 virtual environment.

```sh
python -m pip install pytest-homeassistant-custom-component==0.13.375
python -m pytest -o asyncio_mode=auto --disable-socket --allow-unix-socket tests
```
