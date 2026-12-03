# Parcel Automation Manager

**One Home Assistant automation blueprint, no custom component.** The Parcel Automation Manager uses the [Parcel Aggregator](https://ha-parcel-integrations.github.io/automations/) event contract and built-in Home Assistant actions. It replaces the former custom-component-based version. Neither Python code nor configuration.yaml changes are required.

The advanced companion-based implementation was retired. Editing individual Telegram parcel messages, deleting them automatically and inline callback mute buttons are intentionally not included. The optional helper-backed Telegram overview remains editable.

## Import

[Import the standalone blueprint](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2F3115a083%2Fha-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fparcel_automation_manager%2Fparcel_automation_manager.yaml)

Requirements: Home Assistant 2026.11.0 or newer; Parcel Aggregator; native notify entities and/or the official Telegram bot integration if you enable those channels. **No configuration.yaml edits, no custom integration, and no restart** are necessary to install this blueprint.

You may enable native HA notifications without Telegram, Telegram without native HA, or both. Select recipients explicitly.

## Features

- Select exactly which events produce individual notifications: registered, in transit, out for delivery, at pickup point, delivered, returning, problems, ETA changed, outgoing status and outgoing delivered.
- Independently enable **native Home Assistant notify entities** and **Telegram**.
- Optional emojis, optional sender/contents redaction, carrier exclusions and arbitrary AND/OR notification conditions.
- Quiet hours (default 22:00 to 07:00), with optional urgent delivery problem bypass.
- ETA noise suppression by minimum window shift (default 30 minutes).
- Daily digest (08:00 by default) and pickup reminder (18:00 by default), each independently switchable.
- Telegram message modes: off, individual new alerts, overview, or both.
- Optional standard Text helpers for an editable Telegram overview, one-event deduplication and manually muted tracking numbers.
- All texts, helpers and notification actions operate within HA. No new external service is introduced.

## Optional standard Text helpers

Use **Settings > Devices & services > Helpers > Create helper > Text**.

The following helpers are **optional**. If created, set the **maximum length to at least 100**, without an initial value so HA restores its last state. Assign each created helper to its matching Blueprint input.

| Helper | Example ID | Function |
| --- | --- | --- |
| Telegram summary message state | input_text.parcel_manager_summary | Stores the Telegram message ID and a content hash. Enables editing **one** dashboard message. |
| Last event fingerprint | input_text.parcel_manager_last_event | Stores the last notified event fingerprint and a timestamp. Prevents immediate duplicates of that same event. |
| Muted barcodes | input_text.parcel_manager_muted | Stores a comma-separated list of tracking codes. Manually editable in HA; mutes individual alerts. |

The default placeholder entity IDs do **not** create helpers. You can use the blueprint with **zero** helpers.

**Recommended configuration:** If you want one Telegram summary you can pin and update, create **only the Telegram summary helper**. The first summary is sent automatically when sensor data becomes available and then edited as content changes. Pin the message yourself in Telegram. The stored ID survives HA restarts. If someone deletes that message in Telegram, clear the helper value to generate a new one. Do not copy IDs between chats or automation instances.

**Without a summary helper:** Telegram Summary mode sends a **fresh** overview at the daily digest time, rather than continuously editing a pinned message. It does not create one new message on every sensor update. If pickup reminders are enabled, a separate pickup reminder is sent at its configured time.

### Mute one parcel with Home Assistant

If you create the muted-barcodes Text helper, enter for example:

~~~text
DHL12345678, AMAZON98765
~~~

Both native HA and Telegram **individual alerts** for those exact codes will be suppressed. The parcel remains listed in the overview and is marked "[muted]". Remove the tracking code from the helper to resume alerts.

Text helpers have a **255-character maximum value**. This option is intended for a short mute list. There are **no interactive Telegram mute buttons** in the standalone version.

### Lightweight deduplication

The source integration already combines parcels from different carriers in its aggregated sensors. **The standalone blueprint does not automatically merge different tracking codes**. It additionally supports a limited consecutive-event filter through the optional Text helper:

- Same normalized barcode + same event/status (or ETA), repeated within the configured number of hours: suppressed when it is the **last notified event**.
- Different barcode: never suppressed simply because the sender or delivery date matches.
- Two events interleaved by other parcels: not comprehensively deduplicated.

A comprehensive per-package ledger is not practical or reliable inside one standard Home Assistant Text helper. Prefer an occasional duplicate notification to hiding a real parcel.

## Telegram modes

| Mode | With summary helper | Without summary helper |
| --- | --- | --- |
| Disabled | No Telegram messages | No Telegram messages |
| Individual | New alert message for each selected event | Same |
| Summary | Same single editable message, manually pinnable | A fresh daily overview |
| Both | Individual event messages and one editable overview | Individual events and a fresh daily overview |

Use the official Telegram bot integration and allowlist the chat ID. The blueprint sends with the bot's send_message action and uses edit_message only if a real message ID was saved. It uses plain text formatting to prevent untrusted sender names from breaking Telegram markup.

Home Assistant gets its own, independently selected notify entities. Avoid selecting a Telegram chat as a native recipient and enabling the Telegram bot for that **same** chat unless you explicitly want two messages.

## Design choices and known limitations

- Individual Telegram messages are **not edited or automatically deleted**. Those operations need reliable per-parcel message-ID bookkeeping. This blueprint only edits its **single** overview.
- No Telegram inline keyboards or automatic per-parcel mute/unmute buttons.
- No durable cross-carrier alias matching or multi-parcel event dedup history.
- Package-level mute is **manual** via a standard Home Assistant Text helper and has a 255-character capacity.
- A missed provider event cannot be guaranteed to yield an individual alert. The overview reads current Parcel Aggregator incoming/pickup sensor attributes and updates independently on changes.
- If the message-ID helper refers to a deleted or inaccessible Telegram message, the edit will fail. **Clear the helper** and retrigger the incoming sensor or restart the automation to create another overview.
- One helper is intended for **one** automation and one Telegram chat. Do not share it between separate automations.
- The Telegram API and notification providers can be unavailable. No indefinite retry loop is used.
- The overview lists **active parcels** and deduplicates entries with identical non-empty barcode within the incoming/pickup sensor snapshots; it does not preserve delivery history.
- The daily digest and pickup reminders are based on current sensor attributes and are not an event archive.
- **Migration:** If you previously used the old custom-component-based automation, stop or delete that automation before creating this one to avoid duplicate alerts. Remove the retired `custom_components/parcel_automation_manager/` folder and the `parcel_automation_manager:` integration entry from your own `configuration.yaml`, then restart Home Assistant. The repository no longer ships that integration. The imported blueprint alone cannot remove files from your HA installation.

## Example scenarios

**Native-only:** Keep "Enable native HA notifications" on; choose your notify entities; leave Telegram disabled and all helpers at their defaults. Notifications and a daily digest work immediately.

**Telegram pinned summary:** Set Telegram to Summary; set your allowed Telegram chat ID and select the optional Text helper. Enable or disable native HA independently. The summary is automatically sent and then edited. Pin it manually in Telegram.

**Both channels with parcel mute:** Set Telegram to Both, choose native notify entities and a Telegram chat, create a muted-barcodes helper and enter tracking numbers for shipments you want to quiet. Muted shipments remain in the pinned-style overview.

## Import / update URL

```text
https://github.com/3115a083/ha-blueprints/blob/main/blueprints/automation/parcel_automation_manager/parcel_automation_manager.yaml
```

Blueprints Updater can refresh the blueprint via the source_url. After updating, reload the automation. If your installation uses Blueprints Updater, use Developer Tools > Actions > blueprints_updater.reload to refresh its scan.
