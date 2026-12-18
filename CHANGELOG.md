# Changelog

## 0.2.0

- Export selected settings as a portable ZIP with a single checksummed manifest. Legacy JSON directory transfers still work.
- Preview imports, choose a subset, and report each result with its recovery backup. Repeated imports of unchanged settings are no-ops.
- Approve exact external symlink destinations per configuration in the CLI and browser. Local revisions guard against retargeted links and stale previews.
- Review selected files in the browser and see privacy hints before download. Block additional common credential formats and known state destinations.
- Add cross-root migration, malformed archive, symlink, recovery, CLI and loopback HTTP tests.

## 0.1.0

- Initial CLI and loopback UI for a fixed developer configuration catalog, editing, local backups, and JSON transfers.
