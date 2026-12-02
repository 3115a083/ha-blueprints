# Changelog

## 2026-12-02 | Initial Parcel Automation Manager

- Added one configurable automation blueprint for Parcel Aggregator canonical incoming/outgoing events and daily/pickup schedules.
- Added independent native Home Assistant notify and Telegram delivery. Native HA remains fully usable with Telegram disabled.
- Added one persistent, local companion integration for safe deduplication, per-parcel mute and Telegram message lifecycle.
- Implemented Telegram single editable overview (user-pinnable), editable per-parcel messages, both mode, inline mute controls and best-effort deletion of recent delivered messages.
- Added configurable events, ETA-difference threshold, daily digest, pickup reminders, carrier exclusions, emojis, privacy mode and quiet hours.
- Added exact-tracking-code dedup across carriers and manually verified code aliasing. Never auto-merge different codes based only on sender or ETA; unnumbered events are not suppressed.
- Added local state persistence through Home Assistant Store, startup/sensor reconciliation, bounded histories and error-tolerant notification service calls.
- Added static unit tests and Home Assistant 2026.11.0 integration scenarios with fake notification providers.
- Custom integration must be installed separately in config/custom_components and initialized in configuration.yaml. See README.

## Known limitations

- Telegram API deletion window and provider outages can prevent message deletion or edits.
- Different Amazon/DHL tracking codes require manual linking; fuzzy matching is intentionally disabled.
- Telegram inline buttons require a receive-capable bot and event entity; native notify targets use manual HA mute/unmute actions.
- Real carrier events and actual Telegram/mobile delivery require verification in the user's Home Assistant instance.
