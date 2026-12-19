# Changelog

## 0.3.0

- Reorganize the browser UI around searchable configurations, backups, transfer, settings and offline Help.
- Make import selection actionable only, explain blocked and unchanged files, and report when everything already matches.
- Add syntax-highlighted views and keep a plain-text editor for full-file editing.
- Show and filter local backup records, including damaged or uncatalogued entries, without moving existing backups.
- Save application preferences separately in private root-scoped metadata, and offer opt-in rotating diagnostic logs.
- Add explicit background UI start, status and stop commands without changing foreground startup.

## 0.2.0

- Export selected settings as a portable ZIP with a single checksummed manifest. Legacy JSON directory transfers still work.
- Preview imports, choose a subset, and report each result with its recovery backup. Repeated imports of unchanged settings are no-ops.
- Approve exact external symlink destinations per configuration in the CLI and browser. Local revisions guard against retargeted links and stale previews.
- Review selected files in the browser and see privacy hints before download. Block additional common credential formats and known state destinations.
- Add cross-root migration, malformed archive, symlink, recovery, CLI and loopback HTTP tests.

## 0.1.0

- Initial CLI and loopback UI for a fixed developer configuration catalog, editing, local backups, and JSON transfers.
