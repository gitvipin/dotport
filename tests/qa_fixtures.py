"""Deterministic synthetic environments. All paths are under a caller-owned temp root."""
import base64
import hashlib
import json
import os
from pathlib import Path

from dotport.catalog import targets

CONTENTS = {
    "alias": "alias greet='echo café'\r\n",
    "alias-local": "alias localtest='echo synthetic'\n",
    "bash": "export QA_MODE=fixture\n",
    "bash-profile": "source ~/.bashrc\n",
    "git": "[user]\n name = Synthetic Developer\n email = fixture@example.invalid\n",
    "git-xdg": "[core]\n editor = vi\n",
    "git-local": "[core]\n autocrlf = false\n",
    "vim": "set number\n",
    "vim-dir": "set expandtab\n",
    "screen": "defscrollback 1000\n",
    "vscode": '{"editor.fontSize": 15}\n',
    "vscode-keys": '[{"key":"ctrl+alt+9","command":"workbench.action.files.save"}]\n',
    "codex": 'model = "fixture-model"\n',
    "claude": '{"permissions":{"allow":[]}}\n',
}


def write(root, path, data):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(data)
    return file


def populate(root):
    catalog = targets()
    for key, content in CONTENTS.items():
        write(root, catalog[key].path, content.encode())


def legacy_backup(root, key="alias", data=b"# legacy fixture\n"):
    record = {
        "version": 1, "target": targets()[key].path, "mode": 0o600,
        "sha256": hashlib.sha256(data).hexdigest(),
        "data": base64.b64encode(data).decode(),
    }
    state = root / ".dotport-backups"
    state.mkdir(mode=0o700, exist_ok=True)
    identifier = "a" * 32
    path = write(state, identifier + ".json", json.dumps(record).encode())
    path.chmod(0o600)
    os.utime(path, (1700000000, 1700000000))
    return identifier
