# Changelog

## 2026-12-03 | Standalone Parcel Automation Manager

- Replaced the previous custom-component-based Parcel Automation Manager with one standalone automation blueprint at the **same canonical import URL**.
- Removed the retired local Python companion integration and its service actions. No custom Python component or `configuration.yaml` entry is required.
- Select native Home Assistant notify entities and Telegram bot notifications independently.
- Configure parcel event filters, carrier exclusions, ETA threshold, quiet hours, privacy mode and emoji switch.
- Send a daily digest and pickup reminders from Parcel Aggregator sensors.
- Optionally use standard Home Assistant Text helpers for an editable Telegram overview, consecutive-event deduplication and a manual per-parcel mute list.
- Kept conservative deduplication: never suppress different tracking numbers merely because sender and ETA match.
- Limitations: no editing/deletion of individual Telegram event messages, no interactive Telegram mute buttons and no full multi-parcel deduplication ledger.
- Migration: remove any old Parcel Automation Manager custom component and its `configuration.yaml` entry from your Home Assistant instance manually, then restart HA. Disable the previous automation before enabling the replacement.
