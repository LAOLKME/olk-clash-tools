# Contributing to olk-clash-tools

Use English for documentation, comments, commit messages and pull requests. Keep user-facing translations in the locale catalogs. Preserve the original provider labels in matching rules and test fixtures.

## Local setup

Use Windows, Python 3.11 or later and Node.js 18 or later. The monitor uses the Python standard library. Node.js runs the extension tests. No package installation is required.

```powershell
git clone https://github.com/LAOLKME/olk-clash-tools.git
cd olk-clash-tools
python -B app.pyw
```

The development instance shares the current Windows account’s database and port with the portable app. Close an existing monitor before starting another copy. Use `python -B app.pyw --background` to skip opening the browser.

## Run the tests

```powershell
python -B -m unittest discover -v
node --check web/app.js
node tests/us_nodes.cjs
node tests/egress_ui.cjs
git diff --check
```

Tests use synthetic connections, temporary databases and isolated loopback ports. The cleanup suite requires the Windows .NET Framework 4 compiler. Never aim cleanup tests at a real profile or test auto-switching or blocking on a live subscription.

Exercise extension installation and restoration only with a temporary `APPDATA` and synthetic profile files. Verify the exact original bytes after restoration. The tray owns both commands. Keep profile writes out of the HTTP API and sampling loop.

For UI changes, check English and Simplified Chinese at desktop and narrow widths. Verify keyboard navigation, labels, dialogs, CSV headers, errors and the saved language after a restart. Avoid using real traffic or subscription data in examples.

## Project layout

| Path | Responsibility |
| --- | --- |
| `app.pyw`, `Start.cmd` | Single-instance startup and shutdown |
| `meter/model.py` | Counter deltas, quota estimates, retention and backups |
| `meter/pipe.py`, `meter/guard.py` | Local core communication and opt-in quota control |
| `meter/egress.py`, `meter/geo.py` | On-demand exit checks and optional local network lookups |
| `meter/service.py`, `meter/tray.py` | Sampling, loopback HTTP and Windows notifications |
| `meter/extension.py` | Active profile discovery, script installation and recovery |
| `web/` | Dashboard markup, styles and JavaScript |
| `meter/i18n.py`, `locales/` | Shared translations |
| `extensions/gpt-us.js` | Optional subscription extension |
| `cleanup/` | Standalone Windows Forms cleanup utility |
| `tools/package.py` | Portable archive builder with an explicit file list |

## Localization

Use a descriptive key in [en.json](locales/en.json) and [zh-CN.json](locales/zh-CN.json). Both entries must have the same named placeholders. Keep complete sentences together so translators can change word order.

Use `data-i18n` for plain text, `data-label` for accessible names and `data-tip` for titles. Keep the HTML fallback, English catalog and documentation in English. Refer to the GPT group and the primary proxy group by their roles in English copy. Preserve exact subscription labels in routing logic and compatibility tests. Use `t()` for dynamic dashboard strings and `Message` for backend messages that may outlive a language change. The cleanup build embeds both catalogs so the executable can run independently.

## Build the Windows tools

```powershell
.\cleanup\build.cmd
python -B tools/package.py
```

The first command compiles `Cleanup.exe` with the Windows .NET Framework 4 compiler. The second rebuilds it, downloads the official [CPython 3.15.3 x64 embeddable package](https://www.python.org/downloads/release/python-3153/), verifies its pinned SHA-256 digest and creates `dist/olk-clash-tools-windows-x64.zip`. The archive includes Python’s license under `runtime/LICENSE.txt`.

For an offline build, supply the path to a previously downloaded runtime archive.

```powershell
python -B tools/package.py path\to\python-3.15.3-embed-amd64.zip
```

Update the packaging allowlist whenever a required file is added. Extract the result to a fresh directory and verify the bundled runtime, language catalogs and independent cleanup preview.

## Before opening a pull request

- Describe the change, its user impact and how you tested it.
- Require opt-in for auto-switching and blocking. Limit changes to the GPT selector. Keep the dashboard on loopback.
- Mock all exit services and routing snapshots in automated tests. Never log a real exit IP or include one in a fixture.
- Exclude credentials, profile files, private node names, local databases and exported usage records.
- Use synthetic data in screenshots and bug reports. Include reproducible steps and the relevant client and runtime versions.
