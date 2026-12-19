# Backup and recovery

Existing files are backed up before DotPort replaces them. It also creates an undo record for newly created files. An unchanged import writes nothing and creates no backup. Backups are private, unencrypted records in `.dotport-backups/` under the configuration root. They are never included in a transfer or removed automatically.

In the UI, use **Backups** to restore a file or undo a creation. In the CLI:

```sh
dotport backups alias
dotport restore alias BACKUP_ID
```

Restore normally backs up the displaced version, so it can itself be undone. Undo creation only removes the file if it still matches what DotPort created. For linked files, approval and the original link binding must still match. If only the linked destination file is missing and its parent and link chain are unchanged, a matching linked backup can recover it.

Imports apply each selected file individually, not as a single transaction. If some items fail, consult the result and the backup list, restore any changes you want to undo, then preview again before retrying. A backup may exist even after a failed write; check its target and time before restoring.

The browser lists the selected root's local records newest first. Filter by configuration or use the full list to check damaged records and targets outside the current catalog. Before confirming recovery, check the original target, timestamp and record ID. A ZIP export is not a local recovery record.
