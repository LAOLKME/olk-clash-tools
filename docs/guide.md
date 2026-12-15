# Traffic Meter user guide

[Getting started](../README.md#quick-start) · [Routing](#route-gpt-traffic) · [Blocking](#limits-and-recovery) · [Storage](#manage-history) · [Troubleshooting](#troubleshooting)

## Choose a language

Select **English** or **Simplified Chinese** in the dashboard header. The setting applies to the local monitor, including the tray, notifications and other dashboard tabs. It survives restarts and clearing usage history. The standalone cleanup utility has its own language menu and starts in English.

Changing languages preserves node names, the subscription selector, quota settings and usage records. Existing CSV files keep their original headers.

## Route GPT traffic

The meter identifies GPT requests by an exact selector name in the connection chain. To preserve existing profiles, the selector uses the original identifier in [the extension script](../extensions/gpt-us.js#L2) in both languages. The settings panel shows the literal name to look for in Clash.

1. In **Settings**, expand **First use · Set up the routing script**. Choose **Copy script** or open [gpt-us.js](../extensions/gpt-us.js).
2. In Clash Verge, right-click the subscription you use. Open its extension script editor and back up any existing script. Use the subscription editor, leaving the global script alone.
3. For a new profile or an earlier version of this script, paste the complete script and save. If you maintain a custom script, merge the routing logic instead. For an existing compatible manual selector, append `REJECT` to the list of choices to support blocking.
4. Use **Rule** mode. Open the GPT selector under Proxies and choose a US node. Leave `REJECT` unselected. Selecting it yourself immediately rejects new requests.
5. Make a new ChatGPT request. In the Clash connections view, check that its chain includes the selector and the chosen node. In Traffic Meter, filter **Nodes** by **GPT**.

The script matches US flags, region labels and common city names on each subscription reload. It sorts labeled multipliers from low to high, then lists unlabeled nodes. It never performs a location lookup or speed test. Labels may be inaccurate. The script leaves the input unchanged if no nodes match, the subscription has no rules, or the group already exists.

The rules cover ChatGPT, OpenAI, static assets, user content and associated service domains. See [the domain list](../extensions/gpt-us.js) for the exact matches. An existing leading UDP 443 restriction takes precedence.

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

**Alert only** is the default. Set a limit in MB under **Settings**. Windows attempts one notification per local day when usage reaches the limit. Set it to zero to disable alerts. Windows notification settings can suppress the message.

**Block GPT at the limit** requires a positive limit, Rule mode and a compatible manual selector with a `REJECT` choice. Save and confirm the change. If usage already exceeds the limit, blocking may start immediately. Decreasing the quota or changing multipliers can also trigger it.

| Event | Behavior |
| --- | --- |
| Estimated usage reaches 80% | The meter attempts an early notification. A sample that crosses both thresholds triggers blocking directly. |
| Estimated usage reaches 100% | The meter records your node, selects `REJECT`, checks the result and closes active connections in the GPT group by ID. |
| **Add quota** | Adds MB for the current local day. Access can resume once the new quota exceeds estimated usage. |
| **Pause for today** | Monitoring continues. Select **Resume blocking** to check the limit again immediately. |
| Local midnight | Temporary changes expire. The meter rechecks usage and tries to restore the original node. |
| Disable blocking or quit normally | The meter tries to release its block. Restarting rechecks the saved preference and current usage. |

> [!IMPORTANT]
> A sampled limit can overshoot. Blocking and recovery depend on the monitor, core and routing rules being available. Requests outside the GPT group are unaffected.

If the original node was renamed or removed, pause blocking and pick a replacement in Clash. The meter never guesses a substitute. It does not undo a manually selected `REJECT`. If the meter stopped unexpectedly, restart it to retry recovery. You can also select a node manually after pausing protection. Switching nodes while over quota can trigger another block.

## Manage history

Open **Storage** to see the SQLite database, write log and shared memory sizes. All portable copies under the same Windows account use `%LOCALAPPDATA%\ClashTools\meter.sqlite3`.

- **History retention** offers 7, 30, 90 or 365 days, including today. The default is 90. Expired entries are removed at startup and on a new local day. Reducing the period can permanently remove data after confirmation.
- **Back up now** flushes pending records and verifies a standalone snapshot in the `backups` subfolder. Backups include usage, names, multipliers and preferences. The blocking switch, temporary quota, pause and recovery state are omitted to prevent unintended changes after restoration. Automatic retention leaves backups alone.
- **Compact** reclaims unused pages without deleting history. Allow enough temporary disk space.
- **Clear history** removes all recorded usage and resets alerts, temporary quota and pauses. It keeps settings and backups, then starts a new baseline. The meter tries to restore any node it blocked.

Writes normally commit every ten seconds and on a clean exit. An unexpected shutdown may lose the latest samples.

### Restore a backup

1. Release any active block. Quit Traffic Meter and wait for its tray icon to disappear.
2. Move the current `meter.sqlite3`, `meter.sqlite3-wal` and `meter.sqlite3-shm`, if present, into a separate recovery folder.
3. Copy the chosen snapshot into the data folder and rename the copy to `meter.sqlite3`. Keep the original backup. Never combine a snapshot with log files from another point in time.
4. Start Traffic Meter. The restored retention period applies immediately. Review your limit before enabling blocking again.

## Remove local data

Run `Cleanup.exe` from the portable folder. Review the path, file counts and space estimate. **Also delete local backups** is checked by default. Clear it if you want to keep backups. Release any active block before cleaning.

After confirmation the utility requests a normal shutdown and permanently removes the selected data, known Python caches in that copy and empty related folders. It stops or skips unrecognized databases, unsafe links and files it cannot verify. It leaves the program, Clash files, exported CSVs, browser history and other extracted folders intact. You can then remove the extracted folder yourself.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Dashboard unavailable | Run `Start.cmd`. Check whether another program occupies port 18761. Source users need Python on PATH. |
| Waiting for Clash | Run one compatible core under the same Windows account. Check the client provides a local `verge-mihomo-*` named pipe. |
| GPT shows zero | Confirm Rule mode and inspect a new connection’s chain. Existing connections may retain an older route. |
| Blocking unavailable | Update the subscription script and check the GPT selector is manual and includes `REJECT`. |
| Old dashboard after an upgrade | Quit the previous tray instance, launch the new copy and refresh the browser tab. |

The dashboard validates host, origin and write tokens. Other local applications can still reach the loopback service. Only monitoring requests run by default. Opting into blocking also permits mode and selector checks, targeted selector changes and individual GPT connection closures through the [Mihomo API](https://wiki.metacubex.one/en/api/). A pending node restoration can be retried after disabling protection.
