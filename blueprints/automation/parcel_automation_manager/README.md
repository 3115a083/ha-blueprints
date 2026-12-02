# Parcel Automation Manager

One automation for all [Parcel Aggregator](https://ha-parcel-integrations.github.io/automations/) delivery events, daily summaries and pickup reminders. Native Home Assistant notify entities and Telegram are **separately enabled**. Both may be used simultaneously.

- [Automation blueprint](parcel_automation_manager.yaml)
- [Import into Home Assistant](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2F3115a083%2Fha-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fparcel_automation_manager%2Fparcel_automation_manager.yaml)
- **Minimum tested Home Assistant:** 2026.11.0
- **Required companion component:** custom_components/parcel_automation_manager
- **Required source:** Parcel Aggregator and your installed carriers.

## Why this has a companion component

Native blueprints are ideal for event routing and GUI selectors, but cannot reliably persist hundreds of package identities, dedup fingerprints, mute rules and Telegram message IDs in the standard Text helper (255-character limit). A lightweight **local** companion stores state in Home Assistant's standard versioned Store. It does not query any delivery carriers or transmit data to an external server itself. Notifications use only your installed native notify or Telegram bot integrations.

**The blueprint alone will not work until the companion is installed and loaded.**

## Installation

1. Install Parcel Aggregator and carrier integrations. Confirm its combined sensors and parcel events are available.
2. Copy the complete custom_components/parcel_automation_manager directory from this repository into **config/custom_components/parcel_automation_manager/**. Preserve __init__.py, logic.py, manifest.json and services.yaml.
3. Add the following to configuration.yaml:

   ~~~yaml
   parcel_automation_manager:
   ~~~

4. **Restart Home Assistant.** In Developer Tools > Actions, confirm that parcel_automation_manager.process, parcel_automation_manager.mute and parcel_automation_manager.link_parcels exist. If not, inspect the HA logs.
5. [Import the blueprint](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2F3115a083%2Fha-blueprints%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fparcel_automation_manager%2Fparcel_automation_manager.yaml) and create **one automation** per household.

On updates, copy the changed companion folder and restart HA. Reimport or update the blueprint separately and reload the automation. Standard blueprint import does not install companion components automatically.

## Native Home Assistant notifications

Enable **Native Home Assistant notifications** and select one or more notify entities. The companion calls notify.send_message with a title and body. Home Assistant notification entities, including supported mobile-app targets, can be selected. **You do not need Telegram** for native-only use.

Generic notify entities do not expose Telegram inline mute buttons. Mute or unmute via the Home Assistant Actions interface as described below.

## Telegram notifications

Configure the official [Home Assistant Telegram bot](https://www.home-assistant.io/integrations/telegram_bot/), allowlist your chat, enter its numeric chat ID and enable the Telegram channel in the blueprint. Telegram is **OFF** by default.

| Mode | Behavior |
| --- | --- |
| **Summary** (default) | One continually edited overview message per chat. Pin this message manually in Telegram. |
| **Individual** | One editable Telegram message per parcel; selected subsequent changes update it. |
| **Both** | The continually updated summary, plus selected individual parcel event messages. |

Individual messages optionally include **Mute 24h**, **Mute to delivery** and **Mute permanently**. Muted shipments remain in the summary, marked [muted]. Unmute becomes available when the parcel is muted. The preference is shared with native HA alerts: muting one parcel suppresses new individual notifications through **both** channels.

For inline buttons, configure the Telegram bot with **Polling** or **Webhooks**, not Broadcast, and select the Telegram bot's update event entity under **Telegram bot update EVENT entity**. If allowed user IDs are specified, only those accounts may apply mute preferences. With no user IDs, everyone able to interact with the authorized chat can mute.

Telegram sends, edits, deletions and callback acknowledgments use the official Home Assistant Telegram bot actions. The send response provides the message ID for later updates.

**Delete after delivery:** Optional in Individual/Both. Telegram normally permits deleting ordinary messages only during the first **48 hours** after sending. Deletion is best effort, and older messages may remain. The pinned summary is never automatically deleted.

If you also select your Telegram notify entity as a native recipient and enable Telegram for the same chat, you will receive duplicate deliveries. Keep the two target lists separate unless you explicitly want that.

## Select events

Choose any combination of: new parcel, registered, in transit, out for delivery, at pickup point, delivered, returning, problem, unknown status, ETA changed, outgoing status and outgoing delivered.

The blueprint uses Parcel Aggregator's canonical event families:

- parcel_aggregator_parcel_registered
- parcel_aggregator_parcel_status_changed
- parcel_aggregator_parcel_delivered
- parcel_aggregator_parcel_delivery_time_changed
- parcel_aggregator_outgoing_parcel_status_changed
- parcel_aggregator_outgoing_parcel_delivered

The final delivered transition has its **own delivered event**, not an additional status_changed event. Delivery-window changes are filtered by a configurable minimum difference (default 30 minutes), avoiding rolling-ETA alert floods.

An event not selected for notifications still updates the overview and local bookkeeping. Optional carrier exclusions filter messages and the overview. **Shared notification conditions** in section 01, when configured, gate processing of the affected event or report entirely; Telegram mute/unmute buttons remain available even while these conditions are false. Leave these conditions empty to keep the overview and dedup ledger continuously reconciled.

## Daily summary and pickup reminder

Choose the local times (defaults 08:00 and 18:00) and enable each function separately. The manager reads the standardized parcels attributes of the selected incoming, awaiting-pickup and delivered sensors. It sends a native summary only when relevant parcels are present. Telegram Individual/Both mode may additionally send the report, while Summary mode updates the editable overview without creating a second report message.

The overview is reconciled on parcel-sensor changes, so it remains up to date if a specific event was missed.

## Dedupe: Amazon and DHL

**Identical barcode:** The same tracking code (case-insensitive, trimmed) from Amazon and DHL is one parcel. Its carrier list is merged; identical registration/status updates within the configured dedup window do not trigger duplicate alerts.

**Different barcodes:** Even with matching sender, contents and ETA, two shipments stay separate. Amazon orders may contain two real packages. Ambiguous automatic fuzzy matching can hide a delivery. Never automatically hide these.

If you know two codes refer to **one** physical parcel, explicitly link them with Developer Tools > Actions:

~~~yaml
action: parcel_automation_manager.link_parcels
data:
  instance: automation.parcel_automation_manager
  primary_barcode: AMAZON123
  alias_barcode: DHL456
~~~

Replace the instance entity ID and codes. Manual links survive restarts. Do not link unrelated shipments. No automatic fuzzy matching is performed.

Events with no tracking number cannot be safely matched. Such events are treated conservatively; the system never assumes two uncertain packages are identical.

## Mute and unmute without Telegram

Home Assistant offers the same parcel mute preferences using its Actions panel:

~~~yaml
action: parcel_automation_manager.mute
data:
  instance: automation.parcel_automation_manager
  barcode: DHL456
  mode: 24h
~~~

Valid mute modes are **24h**, **until_delivered**, and **forever**. The second clears when the parcel is delivered, allowing its final event if selected. Forever remains until explicitly reversed.

~~~yaml
action: parcel_automation_manager.unmute
data:
  instance: automation.parcel_automation_manager
  barcode: DHL456
~~~

Muted parcels remain shown in the pinned-style overview as [muted].

## Emoji, privacy and quiet hours

- **Emojis:** ON by default. OFF produces plain text in both channels.
- **Hide sender and contents:** OFF by default. Turn it ON for shared chats or public lock screens. Tracking code and carrier remain visible.
- **Quiet hours:** Default 22:00 to 07:00, with midnight crossing supported. Equal start and end disables the quiet window. The Telegram overview can still be edited silently. Problem alerts may optionally bypass quiet hours. Scheduled reports remain on their chosen schedules.
- **Overview:** Completed shipments are retained for 24 hours by default (configurable 0–168 hours); message length and displayed package count are capped.

## Reliability and limitations

- All package state, dedup fingerprints, mute preferences and Telegram IDs are stored locally through the HA storage API, not edited directly in the .storage folder. Backup contents are sensitive because package sender and contents may be included.
- Event-driven Parcel Aggregator updates require no high-frequency polling. Daily jobs run once per day; sensor changes reconcile the overview.
- Use one automation per household. Multiple instances have separate dedup and mute history and could notify about the same shipment.
- Providers may be offline, and service delivery is best effort. Failure is logged without endless retries.
- Different Amazon and DHL barcodes require **manual verified linking** to avoid suppressing real packages.
- Telegram message deletion is API-limited; if a message was manually deleted, later edits may fail.
- Native notify entities do not automatically provide Telegram mute buttons. Use the HA mute/unmute actions instead.
- No arbitrary service names or webhooks are executed from untrusted parcel data.
- Tests use fake entities and notification providers. Actual delivery, carrier events, Telegram permissions and bot callbacks must be verified on your HA instance.

## Manual test checklist

1. Native-only: enable just HA native and choose a notify entity. Confirm Telegram actions are not called.
2. Telegram-only: verify a summary is sent once and edited thereafter. Pin it manually.
3. Individual Telegram: verify subsequent status updates edit a message and mute buttons work with the selected event entity and authorized chat.
4. Trigger the same barcode via Amazon and DHL. One new-parcel alert should be sent.
5. Create two distinct tracking codes for the same sender and delivery date. Both should remain visible.
6. Verify quiet hours, event selection, emoji toggle, privacy, ETA threshold and pickup reminders.
7. Restart Home Assistant: confirm message IDs, mute states and previous dedup history remain.
8. Test deleting a Telegram message younger than 48 hours and a message older than 48 hours.
9. Verify lagging sensor snapshots do not regress a delivered package to in-transit.

## Update URL

```text
https://github.com/3115a083/ha-blueprints/blob/main/blueprints/automation/parcel_automation_manager/parcel_automation_manager.yaml
```

After merging, import the blueprint from the URL above. Later, reimport/update and reload the automation. Blueprints Updater users can refresh with blueprints_updater.reload; it does not install the companion.
