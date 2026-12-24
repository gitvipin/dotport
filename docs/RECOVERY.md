# Backup and recovery

DotPort saves and verifies a private backup before replacing an existing
configuration during save, template load, import, or restore. A new file
created by those workflows gets an undo record. An unchanged operation writes
nothing. DotPort never removes previous backup versions automatically.

## Review and restore

In **Backups**, search by configuration name or path. Versions are grouped by
original path and ordered newest first. The registered name and category come
from the current local registry, not the backup. Missing files stay in the
inventory, and disabled configurations can be previewed. Re-enable a disabled
registration before restoring it. Unregistered paths are listed, but the app
will not restore them until they are explicitly registered.

Select **Restore** or **Undo creation** to review the selected version and
destination without writing. Select **Confirm restore** or **Confirm undo
creation** in the preview to proceed. If the selected backup or destination
changes while the preview is open, close it and review again. Text previews are
limited to 256 KiB and can show non-text bytes in hexadecimal; restore uses the
full original bytes. For an approved external link, the current destination and
link binding must still match the backup. If only the linked destination file is
missing, a matching backup can recover it as long as the link chain and parent
directory are unchanged.

In the CLI:

```sh
dotport backups
dotport backups alias
dotport restore alias BACKUP_ID --preview
dotport restore alias BACKUP_ID
```

The final CLI command explicitly requests a restore and is non-interactive.
Both interfaces list the same versions. Undo creation only removes an unchanged
DotPort-created file and writes a new backup of the file first. You can restore
that new backup to reverse the removal. If a restore fails after the recovery
backup was created, that backup remains in the inventory. Imports apply each
selected file individually, not as a single transaction.

## On-disk records

Under the selected configuration root (normally your home directory), backup
records have this layout:

```text
.dotport-backups/                  # private directory, mode 0700
└── <32-lowercase-hex-id>.json       # private UTF-8 JSON, mode 0600
```

There are no per-file directories or separate payload files. The formats below
are all still supported:

| Record version | Contents |
| --- | --- |
| 1 | Root-relative `target`, original permission bits in `mode`, exact original file bytes in Base64 `data`, and `sha256` of those bytes. |
| 2 | Root-relative `target`, `absent: true`, and `created_sha256` of the newly created file. No file bytes are stored. |
| 3 | The version 1 fields plus the resolved link `destination` and its `binding`. |

New records also carry `created_at` (Unix seconds) and, when provided by the
workflow, a `reason` (`manual`, `edit`, `template`, `import`, or `restore`).
Historical records show the backup file's modification time as a fallback; an
unrecorded reason stays blank. Backups are not encrypted and can include
sensitive contents. They are not included in export ZIPs.

## Recover without DotPort

Inspect the JSON record to identify its original `target`. For a version 1 or
3 record, decode `data` into a **new scratch file**, then verify the checksum.
For example, this uses only the Python standard library and refuses to
overwrite the output:

```sh
python3 - /path/to/backup.json ./recovered-config <<'PY'
import base64
import hashlib
import json
import os
import sys
from pathlib import Path

record_path, output_path = map(Path, sys.argv[1:])
record = json.loads(record_path.read_text(encoding="utf-8"))
if record.get("version") not in (1, 3):
    raise SystemExit("This record does not contain a saved file.")
data = base64.b64decode(record["data"], validate=True)
if hashlib.sha256(data).hexdigest() != record["sha256"]:
    raise SystemExit("Checksum mismatch; no file written.")
fd = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "wb") as output:
    output.write(data)
PY
```

Review the recovered bytes before copying them into place. Back up any existing
destination yourself and check its path, permissions, and symlink target; the
script does not apply the record's mode or use saved paths as instructions.
Version 2 records cannot recover file contents. Do not delete a file based
solely on an undo record.
