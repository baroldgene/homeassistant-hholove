# HHOLOVE for Home Assistant

HHOLOVE is a read-only custom integration for the HHOLOVE / ABRCT Open-Top L1 automatic litter box. It reads the global HHOLOVE cloud activity feed once per account every 10 minutes, using Home Assistant’s configured time zone.

## Install and set up

1. Pair the L1 with your account in the HHOLOVE app.
2. Install the integration using one of these methods.
   - **HACS** — Open **HACS → ⋮ → Custom repositories**, add `https://github.com/baroldgene/homeassistant-hholove` as an **Integration**, then download **HHOLOVE**.
   - **Manual** — Copy `custom_components/hholove` from this repository into the `custom_components` directory in your Home Assistant configuration folder. The manifest should be at `config/custom_components/hholove/manifest.json`.
3. Restart Home Assistant. Go to **Settings → Devices & services → Add integration**, select **HHOLOVE**, and enter the owner account’s email and password.

Home Assistant stores the email and password in the config entry so it can sign in again after a restart. Cloud session tokens are held in memory.

## Entities and verified scope

- **Daily visit count** uses the per-device total reported by the feed. A count of zero is valid. A missing count appears as unknown.
- **Cloud connectivity** shows connected for `online` and disconnected for `offline`. Other values appear as unknown. Both entities become unavailable when an integration update fails.

The short live check verified login, token renewal, and three feed reads for one paired L1. The cloud reported that the box was online and its daily count was zero. Nonzero counts, the daily reset, visit timestamps, weight units, cleaning and fault events, offline transitions, sustained polling, and use alongside the phone app still need live verification. The integration uses the devices returned by the feed, which does not have a verified model identifier. Tuya authorization, device controls, and event-based sensors are outside this release.

## Offline tests

Run these commands in a Python 3.14 virtual environment.

```sh
python -m pip install pytest-homeassistant-custom-component==0.13.375
python -m pytest -o asyncio_mode=auto --disable-socket --allow-unix-socket tests
```
