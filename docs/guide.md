# Traffic Meter user guide

[Getting started](../README.md#quick-start) · [Routing](#route-gpt-traffic) · [Exit IPs](#check-exit-ips) · [Quota actions](#limits-and-recovery) · [Storage](#manage-history) · [Troubleshooting](#troubleshooting)

## Choose a language

Choose **English** or **Chinese** in the dashboard header. The Chinese option uses Simplified Chinese. The setting applies to the local monitor, including the tray, notifications and other dashboard tabs. It survives restarts and clearing usage history. The standalone cleanup utility has its own language menu and starts in English.

Changing languages preserves node names, the subscription selector, quota settings and usage records. Existing CSV files keep their original headers.

## Route GPT traffic

Traffic Meter identifies GPT requests by the selector name in the connection chain. Look for the group starting with **GPT** under **Proxies**. Its [exact identifier](../extensions/gpt-us.js#L2) stays the same in both languages so that switching languages preserves your routing rules.

### Set up a new computer from the tray

1. Select your subscription in Clash Verge and close any open script editor.
2. Right-click the **Traffic Meter** tray icon and choose **Enable GPT extension**. Check the profile and filename before confirming. The bundled script replaces any custom code for that profile. To keep custom logic running, cancel and integrate the script manually.
3. In Clash Verge, open **Profiles** and choose **Reactivate Profiles**, or restart Clash Verge. The tray confirms a file change. Clash Verge loads the rules on reactivation.
4. Use **Rule** mode. In **Proxies**, select a US node in the GPT group. Make a new ChatGPT request and check its connection chain. The quota action stays at **Alert only** on a new installation.

Traffic Meter reads the active profile and its dedicated script reference from `profiles.yaml`. It supports the standard Windows data folders for Clash Verge for v2free and Clash Verge Rev under `%APPDATA%`. It requires one matching folder and an existing, unshared script. Ambiguous profiles, unexpected paths and linked files stop installation. Neither the dashboard nor the sampler can trigger a script change.

### Restore the original script

Select the same profile. If you use a quota action, change it to **Alert only**, save and wait for the previous GPT selection to be released. Right-click the Traffic Meter tray icon, choose **Restore original script**, confirm and reactivate the profile in Clash Verge.

The first install saves the exact original bytes beside the script as `<script>.js.olk-backup`. Enabling again keeps that backup, including when you update the bundled extension. Restoration moves the backup back into place. If you already pasted the same script manually, there is no earlier copy for Traffic Meter to recover.

If the script or backup has changed, the tool refuses to overwrite it. Save a copy of both files before comparing them in the Clash Verge `profiles` folder. The backup contains the original JavaScript and may contain private settings. Keep it private. **Cleanup.exe** leaves both files in place, so restore before removing the tool if you want to undo the routing change.

### Install manually

1. Open [Settings](http://127.0.0.1:18761/#quota-settings) and choose **Copy full script** under **At the daily limit**. The complete [routing script](../extensions/gpt-us.js) includes US node filtering, a link to the primary selector when available, and a `REJECT` option. **View script** shows exactly what will be copied.
2. In Clash Verge, right-click your subscription and open **Extension script**. Back up any custom code first. Leave the global script alone.
3. Select all text in the editor, paste the full script and save. If your browser blocks clipboard access, the dashboard selects the script for you. Press **Ctrl+C** to copy it.
4. Use **Rule** mode. Open the GPT selector under Proxies and choose a US node. Leave `REJECT` unselected. Selecting it yourself immediately rejects new requests.
5. Make a new ChatGPT request. In the Clash connections view, check that its chain includes the selector and the chosen node. In Traffic Meter, filter **Nodes** by **GPT**.

The script matches US flags, region labels and common city names on each subscription reload. It sorts labeled multipliers from low to high, then lists unlabeled nodes. It never performs a location lookup or speed test. Labels may be inaccurate. The script leaves the input unchanged if no nodes match, the subscription has no rules, or the group already exists.

The rules cover ChatGPT, OpenAI, static assets, user content and associated service domains. See [the domain list](../extensions/gpt-us.js) for the exact matches. An existing leading UDP 443 restriction takes precedence.

## Check exit IPs

With Clash in **Rule** mode, choose **Check all** in **Exit IPs** or **Check** on one card. Use the copy button beside an address to copy just that IP. Results show the time of the last check, even if you are browsing a historical date.

| Card | HTTPS destination | Required route |
| --- | --- | --- |
| Domestic IP | [IPIP](https://myip.ipip.net/) | The connection exits through DIRECT. The country depends on your actual network. |
| Primary proxy IP | [IP.SB](https://ip.sb/api/) at `api.ip.sb/geoip` | The chain includes the primary selector and its current proxy, outside the GPT group. |
| GPT IP | [ChatGPT](https://chatgpt.com/cdn-cgi/trace) | The connection passes through the GPT selector and its current choice. The check is skipped while GPT is blocked. |

The meter opens an HTTPS tunnel through the local HTTP or mixed port. It matches the tunnel against the live Clash connection list by host, ports, protocol and local address. A missing, ambiguous or unexpected chain produces a warning. An IP check never selects a node, changes routing rules or retries over a different route.

The GPT card also checks whether other active ChatGPT and OpenAI connections pass through the GPT group. If none are visible, only the diagnostic request was verified. Different websites, IPv4 and IPv6, and existing connections can use different exits. A shared IP is expected when following the primary proxy. Two different proxies can also share an address. A change alert compares successful checks in the current tab.

Each HTTPS service can see the source IP of its own request. Requests carry no browser cookies, account credentials or subscription details. They use a small amount of traffic that can count toward your quota. The meter estimates location from the response and can read network information from local Clash Verge `ASN.mmdb` and `Country.mmdb` files. It does not download databases or forward a result to a second service. A Cloudflare data center is not a reliable indication of the exit city.

**Manual only** is the default. The 15, 30 and 60 minute schedules run only while this tab is visible. Reloading clears results and disables the schedule. Closing the dashboard stops checks. IPs are excluded from traffic history, backups, CSV exports and notifications.

## Read the numbers

| Metric | Meaning |
| --- | --- |
| Transferred | Observed increase in uploaded and downloaded bytes. |
| Estimated usage | Sum of each node’s transferred bytes multiplied by its rate. Direct traffic counts as zero. |
| Unattributed | Positive difference between the core total and assigned traffic. Excluded from quota estimates. |
| Monitored | Time covered by valid pairs of snapshots. |
| Month to date | Estimated usage from retained records through the selected date. |

Units are decimal. One MB equals 1,000,000 bytes. A node can appear in both GPT and other proxy traffic. Only its GPT traffic counts toward the daily limit.

The meter recognizes the provider’s numeric multiplier label in a node name. A star indicates the 1× fallback. Select a multiplier to override it. Clear the field to resume automatic detection. Edits recalculate estimates for that node across retained days while preserving measured byte counts. Check overrides again after a node is renamed.

The first sample establishes a baseline. A failed read, a gap longer than five seconds or a decrease in core counters resets it. A sample spanning midnight counts toward the day it ends. The meter cannot reconstruct traffic from before startup, while sleeping or during a disconnection. The live chart always shows the last 60 seconds.

## Limits and recovery

Choose a daily quota in MB and an action in **Settings → At the daily limit**.

- **Alert only** is the default. The meter requests one Windows notification per local day at 100%. Enter zero to turn off alerts. Windows can suppress notifications.
- **Auto-switch** makes new GPT connections follow the current choice in the primary proxy group. It leaves the primary group and existing connections alone. That route may be outside the US and usage continues at the applicable multiplier.
- **Block GPT** selects `REJECT` in the GPT group, checks the result and closes active connections in that group by ID. This requires a `REJECT` option in the GPT selector.

For either active option, use Rule mode, enter a positive limit, then choose **Save and enable** and confirm. The meter warns at 80% and acts at 100%. A single sample may cross both thresholds. Enabling an action, lowering the limit or editing multipliers can trigger it immediately.

### How auto-switching follows the primary group

The primary proxy group is the manual selector you use for regular traffic. The [routing script](../extensions/gpt-us.js) links that selector after the US nodes if it finds one matching manual group without a reference back to the GPT group. At the limit the meter then selects that group, so Clash handles subsequent route changes. Check the primary selection before changing it to a direct or blocked route, as GPT follows a linked group too.

If the GPT selector has no link, the meter can still mirror the selected proxy when it is listed in both groups. It checks for changes about every five seconds while over quota. If the route is unavailable, the meter reports the problem and retries. It never substitutes a lower multiplier or switches to blocking on failure. To support routes outside the GPT list, use **Copy full script** and follow the [routing steps](#route-gpt-traffic).

### Restoring a selection

| Event | Behavior |
| --- | --- |
| **Add quota** | Adds MB for the current local day. The meter tries to restore your original selection once the new limit exceeds estimated usage. |
| **Pause for today** | Tries to restore the original selection and keeps counting. **Resume protection** checks the limit again immediately. |
| Local midnight | The extra quota and pause expire. The meter checks the new day’s usage and tries to restore the original selection. |
| Select **Alert only** or quit normally | The meter tries to restore the previous selection. Restarting checks the saved action and the current usage. |

> [!IMPORTANT]
> Usage can overshoot a sampled limit. Switching, blocking and recovery depend on the monitor, core and routing rules being available. Requests outside the GPT group are unaffected.

If a saved node was renamed or removed, pause protection and pick a replacement in Clash. The meter leaves a manually selected `REJECT` in place. Changing the GPT selection manually while the meter is following a route pauses auto-switching for the day when the change is detected. In blocking mode, selecting another node while over quota can trigger another block. After an unexpected shutdown, restart the meter to retry recovery.

## Manage history

Open **Storage** to see the SQLite database, write log and shared memory sizes. All portable copies under the same Windows account use `%LOCALAPPDATA%\ClashTools\meter.sqlite3`.

- **History retention** offers 7, 30, 90 or 365 days, including today. The default is 90. Expired entries are removed at startup and on a new local day. Reducing the period can permanently remove data after confirmation.
- **Back up now** flushes pending records and verifies a standalone snapshot in the `backups` subfolder. Backups include usage, names, multipliers and preferences. The quota action, temporary quota, pause and recovery state are omitted to prevent unintended changes after restoration. Automatic retention leaves backups alone.
- **Compact** reclaims unused pages without deleting history. Allow enough temporary disk space.
- **Clear history** removes all recorded usage and resets alerts, temporary quota and pauses. It keeps settings and backups, then starts a new baseline. The meter tries to restore the original GPT selection.

Writes normally commit every ten seconds and on a clean exit. An unexpected shutdown may lose the latest samples.

### Restore a backup

1. Pause any active quota action. Quit Traffic Meter and wait for its tray icon to disappear.
2. Move the current `meter.sqlite3`, `meter.sqlite3-wal` and `meter.sqlite3-shm`, if present, into a separate recovery folder.
3. Copy the chosen snapshot into the data folder and rename the copy to `meter.sqlite3`. Keep the original backup. Never combine a snapshot with log files from another point in time.
4. Start Traffic Meter. The restored retention period applies immediately. Review your limit before enabling a quota action again.

## Remove local data

Run `Cleanup.exe` from the portable folder. Review the path, file counts and space estimate. **Also delete local backups** is checked by default. Clear it if you want to keep backups. Pause any active quota action before cleaning.

After confirmation the utility requests a normal shutdown and permanently removes the selected data, known Python caches in that copy and empty related folders. It stops or skips unrecognized databases, unsafe links and files it cannot verify. It leaves the program, Clash files, exported CSVs, browser history and other extracted folders intact. You can then remove the extracted folder yourself.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Dashboard unavailable | Run `Start.cmd`. Check whether another program occupies port 18761. Source users need Python on PATH. |
| Waiting for Clash | Run one compatible core under the same Windows account. Check the client provides a local `verge-mihomo-*` named pipe. |
| GPT shows zero | Confirm Rule mode and inspect a new connection’s chain. Existing connections may retain an older route. |
| Exit IP unavailable | Check Rule mode, the local HTTP or mixed port and the actual chain for the listed destination. A timeout or invalid response affects only the corresponding card. |
| Auto-switch unavailable | Check Rule mode and the primary selector’s current choice. If it is missing from the GPT group, use **Copy full script** in Settings and save it in your subscription’s extension editor. |
| Blocking unavailable | Choose **Copy full script** in Settings, paste it into your subscription’s extension editor and save. Check that the GPT group includes `REJECT`. |
| Old dashboard after an upgrade | Quit the previous tray instance, launch the new copy and refresh the browser tab. |

The dashboard validates host, origin and write tokens. Other local applications can still reach the loopback service. Only monitoring requests run by default. Auto-switch and Block GPT allow mode and selector checks and changes to the GPT selector. Only Block GPT requests individual GPT connection closures through the [Mihomo API](https://wiki.metacubex.one/en/api/). A pending node restoration can be retried after disabling protection.
