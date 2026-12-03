# Changelog

## 2026-12-03 | Initial standalone blueprint-only variant

- Added Parcel Automation Manager Lite as an independent alternative requiring no custom component.
- Added separate native Home Assistant notify and Telegram notification channels.
- Added event filters, carrier exclusions, ETA threshold, quiet hours, privacy mode and emoji switch.
- Added daily digest and pickup reminders using Parcel Aggregator sensors.
- Added optional Text-helper-backed editable Telegram overview with stable message ID and content hash, and daily-only fallback without a helper.
- Added optional consecutive-event deduplication helper and manual per-parcel mute list helper.
- Kept the full Parcel Automation Manager blueprint and companion unchanged.
- Documented explicit limitations: no individual Telegram editing/deleting, no callback mute controls or complete multi-parcel dedup ledger.
