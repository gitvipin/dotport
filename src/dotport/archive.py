"""Bounded, extraction-free transport for DotPort ZIP archives."""

from io import BytesIO
import os
import re
import stat
from unicodedata import normalize
import zipfile
import zlib

from .config import ConfigError
from .registry import _portable_path

MANIFEST = "dotport.json"
FILE_MANIFEST = "manifest.json"
FILE_PREFIX = "files/"
MAX_TEXT = 256 * 1024
MAX_BUNDLE = 8 * 1024 * 1024
MAX_ARCHIVE = MAX_BUNDLE + 65536

_WINDOWS_RESERVED = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])")


def portable_file_path(path):
    if _portable_path(path) != path or any(
        re.search(r'[<>:"|?*\x7f\ud800-\udfff]', part)
        or part.endswith((".", " "))
        or _WINDOWS_RESERVED.fullmatch(part.partition(".")[0].rstrip())
        for part in path.split("/")
    ):
        raise ConfigError("Expected a canonical, portable configuration path")
    return path


def _check_file_paths(paths):
    files = set()
    directories = {}
    for path in paths:
        folded = normalize("NFC", path.casefold())
        if folded in files:
            raise ConfigError("Duplicate ZIP configuration path")
        files.add(folded)
        parent = path
        while "/" in parent:
            parent = parent.rsplit("/", 1)[0]
            if directories.setdefault(normalize("NFC", parent.casefold()), parent) != parent:
                raise ConfigError("Ambiguous ZIP directory path")
    if files.intersection(directories):
        raise ConfigError("ZIP file and directory paths collide")


def pack(manifest, payloads=None):
    """Pack a legacy manifest, or a v2 manifest with root-relative file bytes."""
    if payloads is not None:
        _check_file_paths(portable_file_path(path) for path in payloads)
    if len(manifest) + sum(map(len, (payloads or {}).values())) > MAX_BUNDLE:
        raise ConfigError("Bundle exceeds the 8 MiB limit; export fewer configurations")
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST if payloads is None else FILE_MANIFEST, manifest)
        for path, data in (payloads or {}).items():
            archive.writestr(FILE_PREFIX + path, data)
    if output.tell() > MAX_ARCHIVE:
        raise ConfigError("ZIP exceeds the compressed size limit")
    return output.getvalue()


def _read_entry(archive, entry):
    if entry.flag_bits & 0x41:
        raise ConfigError("Encrypted ZIP archives are not supported")
    if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ConfigError("Unsupported ZIP compression method")
    kind = stat.S_IFMT(entry.external_attr >> 16)
    if kind not in (0, stat.S_IFREG) or entry.external_attr & 0x10:
        raise ConfigError("ZIP members must be regular files")
    with archive.open(entry) as stream:
        content = stream.read(entry.file_size + 1)
    if len(content) != entry.file_size:
        raise ConfigError("Invalid ZIP member size")
    return content


def unpack(data):
    """Return legacy manifest bytes, or a v2 manifest and file payloads."""
    if len(data) > MAX_ARCHIVE:
        raise ConfigError("ZIP exceeds the compressed size limit")
    if not data.startswith(b"PK\x03\x04"):
        raise ConfigError("Expected a DotPort ZIP archive")
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = {}
            total = 0
            for entry in archive.infolist():
                name = entry.orig_filename
                if name in entries:
                    raise ConfigError("Duplicate ZIP member")
                if name.startswith(FILE_PREFIX):
                    portable_file_path(name.removeprefix(FILE_PREFIX))
                    if entry.file_size > MAX_TEXT:
                        raise ConfigError("ZIP configuration exceeds the 256 KiB limit")
                elif name not in (MANIFEST, FILE_MANIFEST):
                    raise ConfigError("Unexpected ZIP member")
                total += entry.file_size
                if total > MAX_BUNDLE or entry.compress_size > MAX_ARCHIVE:
                    raise ConfigError("ZIP manifest or file payloads exceed the size limit")
                entries[name] = entry
            if set(entries) == {MANIFEST}:
                return _read_entry(archive, entries[MANIFEST])
            if FILE_MANIFEST not in entries or MANIFEST in entries:
                raise ConfigError("ZIP must contain a single DotPort manifest")
            manifest = _read_entry(archive, entries.pop(FILE_MANIFEST))
            _check_file_paths(name.removeprefix(FILE_PREFIX) for name in entries)
            return manifest, {name.removeprefix(FILE_PREFIX): _read_entry(archive, entry)
                              for name, entry in entries.items()}
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, UnicodeError, zlib.error) as exc:
        raise ConfigError("Malformed or unsupported ZIP archive") from exc


def read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ConfigError("Expected a regular archive file")
        data = stream.read(MAX_ARCHIVE + 1)
    return unpack(data) if data.startswith(b"PK") else data
