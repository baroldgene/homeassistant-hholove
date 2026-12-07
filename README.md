# HHOLOVE for Home Assistant

HHOLOVE is a custom integration for the HHOLOVE / ABRCT Open-Top L1 automatic litter box.

## Set up a Tuya Smart-paired L1

Use Home Assistant 2026.12 or later. Install HHOLOVE through HACS or copy `custom_components/hholove` into your Home Assistant configuration folder, then restart Home Assistant to load the new version.

1. Keep the L1 paired in Tuya Smart and add it to Home Assistant's built-in Tuya integration.
2. In **Settings → Devices & services → Add integration**, select **HHOLOVE**, then **Tuya Smart-paired Open-Top L1**.
3. Select the existing box and enter your [Tuya Smart Control API key](https://tuya.ai/developer). Select **Hide the old L1 package entities** if you installed the YAML package for this box.
4. Open the existing Tuya device page. HHOLOVE adds **Clean**, **Empty**, status, connectivity, alarms, settings, and activity entities to that page. It hides duplicate Tuya quirk entities while preserving their entity IDs.

Smart Control reads current state at setup and on reconnect. A WebSocket receives push updates, with a ten-minute snapshot refresh as a fallback. Settings include clumping delay, sleep schedule, child lock, kitten mode, indicator, buzzer, automatic homing, and waste-bin reminders. Use the separate **HHOLOVE: Factory reset L1** action with an explicit confirmation for a factory reset.

Activity starts when the integration receives the L1's reports. **Daily visits** and **Average visit duration** use timestamped visits from the Home Assistant time zone. The `complete_today` attribute shows whether the integration has continuous coverage since midnight. **Last cleaned** uses reported automatic and manual cleaning events. Activity survives integration reloads and restarts.

To import available older activity and fill connection gaps, link the same Tuya Smart account to a [Tuya Developer Platform project](https://developer.tuya.com/en/docs/developer/apply-cloud-api-key?id=Kff30z8sv62ah) authorized for report logs. Enter its Client ID, Client Secret, and data center during setup or in **Reconfigure**. The integration imports up to seven days of available reports and keeps recording subsequent activity. The raw visit weight is diagnostic until the L1's weight unit is verified. Compare an ordinary visit and a completed cleaning cycle with the app to validate the event format on your firmware.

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

## Earlier Tuya Smart quirk and package

These files document the older setup. One L1 paired in Tuya Smart appeared in Home Assistant as **Automatic Cat litter Box lite** with no entities. Its Tuya diagnostics identified product `uksandhg0oisxein` and category `msp`, with empty datapoint definitions. The optional [Tuya quirk](tuya_quirks/msp_uksandhg0oisxein.py) maps operating state (DP 108) to **Status** and two alarm flags (DP 111) to **Bag full** and **Cover off** in the built-in Tuya integration.

Copy the quirk file to `tuya_quirks/` in the Home Assistant configuration folder, alongside `configuration.yaml`, and reload the **Tuya** entry for the litter box. Home Assistant received a live `clean` update during a cleaning cycle. The other five states and alarm mappings passed offline tests. Re-pairing can change the device ID, so these sensors appear on the Tuya device page independently of the HHOLOVE entities. [Tuya quirk installation](https://github.com/home-assistant-libs/tuya-device-handlers#writing-a-quirk)

For current values after startup or a Tuya reload, add `hholove_l1_tuya_status_url` and `hholove_l1_tuya_authorization` to `secrets.yaml` using the format below. The quirk fetches one snapshot when it loads and applies it only to the matching box. Subsequent updates to the native Tuya entities come from Tuya push reports. If the startup read is unavailable, those entities wait for the next report.

The quirk also maps **Visits** (DP 105) and **Visit duration** in seconds (DP 106). It assigns these display names when the sensors have no custom names. The quirk preserves a reported zero count and leaves missing readings unknown. Whether those readings match the app's daily total and average duration still needs a live comparison.

### Optional Clean and Empty buttons

The optional [Home Assistant package](examples/hholove_tuya_l1.yaml) adds **HHOLOVE L1 Clean** and **HHOLOVE L1 Empty** buttons through the Tuya Smart Control API. It also provides three **HHOLOVE L1 Cloud** sensors for on-demand and periodic reads. Use `homeassistant.update_entity` on **HHOLOVE L1 Cloud status** to refresh all three on demand.

Use **HHOLOVE L1 Clean** for manual cleaning. Tuya's built-in cloud connection rejected this model's clean command with error `2008`. The package uses the Smart Control endpoint that worked on the L1. [Tuya quirks guide](https://github.com/home-assistant-libs/tuya-device-handlers/blob/main/docs/unsupported-category-or-dpcode.md#commands-rejected-by-the-cloud)

1. Copy `examples/hholove_tuya_l1.yaml` to `packages/hholove_tuya_l1.yaml` in your Home Assistant configuration folder. If you already load packages from `packages/`, HA will pick up the file. Otherwise add it to your existing `homeassistant:` configuration:

   ```yaml
   homeassistant:
     packages:
       hholove_tuya_l1: !include packages/hholove_tuya_l1.yaml
   ```

2. Add these entries to `secrets.yaml`. Use the regional API host for your [Tuya Smart Control key](https://tuya.ai/developer/docs#auth-data-centers) and the L1's Tuya Smart device ID:

   ```yaml
   hholove_l1_tuya_status_url: "https://<regional-host>/v1.0/end-user/devices/<device-id>/detail"
   hholove_l1_tuya_command_url: "https://<regional-host>/v1.0/end-user/devices/<device-id>/shadow/properties/issue"
   hholove_l1_tuya_authorization: "Bearer <Tuya Smart Control key>"
   ```

3. Check the configuration and restart Home Assistant once to load RESTful Command. A quick YAML reload can show the buttons before the REST actions are registered. If pressing a button gives **Action not found**, check **Tools → Actions** for `rest_command.hholove_l1_tuya_clean` and `rest_command.hholove_l1_tuya_empty`. After the first successful startup, use `rest_command.reload` for changes to the commands.

Both package buttons were tested on a Tuya Smart-paired Open-Top L1 after the first restart.

To show the existing buttons on the Tuya device page, use [Device Tools](https://github.com/EuleMitKeule/device-tools/releases/tag/2.1.0-beta.1). Version `2.1.0-beta.1` was tested offline on HA 2026.12.0. Add a Device Tools integration entry, choose **Change a device and assign entities to it**, select the Tuya litter box, then select both buttons under **Assigned entities**. This preserves their entity IDs and actions. [Installing pre-releases in Marketplace](https://www.home-assistant.io/integrations/marketplace/#keeping-installations-up-to-date)

## Offline tests

Run these commands in a Python 3.14 virtual environment.

```sh
python -m pip install pytest-homeassistant-custom-component==0.13.375
python -m pytest -o asyncio_mode=auto --disable-socket --allow-unix-socket tests
```
