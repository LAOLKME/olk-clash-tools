# olk-clash-tools

**Traffic Meter for Clash Verge on Windows**

See which nodes are using your data and how much of your subscription quota they may consume. Traffic Meter runs in the Windows system tray and serves a dashboard on your computer. Monitoring leaves Clash Verge files untouched. You can optionally install or restore the active profile’s GPT extension from the tray.

[Quick start](#quick-start) · [User guide](docs/guide.md) · [Build and test](CONTRIBUTING.md) · [GPL-3.0-only](LICENSE)

## Quick start

1. Start Clash Verge. Traffic Meter requires a single compatible Mihomo core with a local Windows named pipe. The reference client is Clash Verge for v2free 2.5.25.
2. Extract the portable Windows x64 package or [download the source](https://github.com/LAOLKME/olk-clash-tools/archive/refs/heads/main.zip). The portable package includes Python. The source requires Python 3.11 or later with `pythonw.exe` on your PATH.
3. Double-click **`Start.cmd`**. The [local dashboard](http://127.0.0.1:18761/) opens in your browser. Wait for **Monitoring**.
4. Choose **English** or **Chinese** in the language menu. The dashboard, tray and notifications remember your selection.
5. For separate GPT routing, right-click the Traffic Meter tray icon and choose **Enable GPT extension**. Confirm the profile, then reactivate it in Clash Verge. In Rule mode, select a US node in the GPT group. See [setup and recovery](docs/guide.md#route-gpt-traffic).

Closing the tab keeps monitoring active. Double-click the tray icon to reopen the dashboard. To stop, right-click the icon and choose **Quit monitoring**.

> [!NOTE]
> The dashboard starts in English. The default quota action is **Alert only**. The optional [routing script](extensions/gpt-us.js) enables separate GPT accounting. You can monitor other proxy and direct traffic without installing it.

## What you can do

| Task | Where to start |
| --- | --- |
| Compare data transferred with estimated quota usage | **Nodes** shows uploads, downloads and the multiplier for each route. |
| Check which days used the most data | **Daily history** shows 7 or 30 days. Select a date to inspect its nodes. |
| Estimate GPT traffic separately | [Set up the GPT selector](docs/guide.md#route-gpt-traffic) and choose a US node manually. |
| Compare exit IPs | In **Exit IPs**, choose **Check all** or [check one route](docs/guide.md#check-exit-ips) at a time. |
| Choose what happens at the daily limit | **Settings** offers alerts, automatic switching and GPT blocking. |
| Keep or remove local records | **Storage** manages retention, backups, compaction and history. |
| Export data | **Export CSV** saves the current table with byte counts and localized headers. |

### Understand the estimate

A node with a 2× multiplier that transfers 75 MB up and 425 MB down consumes an estimated **1,000 MB** of quota. The meter samples active connections every 0.5 seconds. It may miss brief connections and final bytes. Your provider determines the actual charge.

### Daily GPT limit

Open **Settings → At the daily limit**. The default limit is 1,000 MB of estimated daily GPT usage.

| Action | What happens at the limit |
| --- | --- |
| **Alert only** (default) | Shows a notification and keeps your routing unchanged. |
| **Auto-switch** | New GPT connections follow the current selection in your primary proxy group. Existing connections stay open and usage continues. The route can be outside the US. |
| **Block GPT** | Selects `REJECT` and closes existing GPT connections, including routed ChatGPT, Codex and API requests. |

Auto-switch and Block GPT require confirmation. Both warn at 80% and change only the GPT selector. Use **Add quota** or **Pause for today** to release the action. Keep the meter running so it can try to restore the original selection at local midnight. See [limits and recovery](docs/guide.md#limits-and-recovery).

## Privacy and compatibility

- The dashboard listens on `127.0.0.1:18761`. All web assets and translations ship with the project.
- Usage, node names and preferences stay in `%LOCALAPPDATA%\ClashTools`. The meter discards raw snapshots after sampling and keeps connection IDs in memory only. It does not log destination hostnames or IP addresses.
- Monitoring uses the existing local named pipe. No additional Clash control port, subscription URL or access key is required.
- The optional tray installer replaces the active profile’s extension script after confirmation and keeps the original beside it. **Restore original script** reverses this change. Both actions leave the global script, subscription data and Clash Verge installation untouched.
- IP checks are optional. Each check makes a small HTTPS request to IPIP, IP.SB or ChatGPT. Each service sees the IP used to reach it. The meter keeps results in the current tab and excludes addresses from its database, backups and CSV exports.
- The [standalone cleanup utility](docs/guide.md#remove-local-data) removes recognized local data after confirmation. It ships in the portable package and can be [built from source](CONTRIBUTING.md#build-the-windows-tools).

This project is an independent utility. It does not provide proxy nodes, subscriptions or a VPN service.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for Windows setup, tests, localization and packaging. Remove node names, credentials and personal network information from issue reports.

Copyright © 2026 LAOLKME. Distributed under the [GNU General Public License v3.0 only](LICENSE).
