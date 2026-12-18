"""Bounded, extraction-free transport for the versioned DotPort manifest."""

from io import BytesIO
import os
import stat
import zipfile
import zlib

from .config import ConfigError

MANIFEST = "dotport.json"
MAX_BUNDLE = 8 * 1024 * 1024
MAX_ARCHIVE = MAX_BUNDLE + 65536


def pack(manifest):
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST, manifest)
    return output.getvalue()


def unpack(data):
    if len(data) > MAX_ARCHIVE:
        raise ConfigError("ZIP exceeds the compressed size limit")
    if not data.startswith(b"PK\x03\x04"):
        raise ConfigError("Expected a DotPort ZIP archive")
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) != 1 or entries[0].orig_filename != MANIFEST:
                raise ConfigError("ZIP must contain exactly one entry named dotport.json")
            entry = entries[0]
            if entry.flag_bits & 0x41:
                raise ConfigError("Encrypted ZIP archives are not supported")
            if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ConfigError("Unsupported ZIP compression method")
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if kind not in (0, stat.S_IFREG) or entry.external_attr & 0x10:
                raise ConfigError("ZIP manifest must be a regular file")
            if entry.file_size > MAX_BUNDLE or entry.compress_size > MAX_ARCHIVE:
                raise ConfigError("ZIP manifest exceeds the size limit")
            with archive.open(entry) as stream:
                content = stream.read(MAX_BUNDLE + 1)
                if len(content) != entry.file_size or len(content) > MAX_BUNDLE:
                    raise ConfigError("Invalid ZIP manifest size")
                return content
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, UnicodeError, zlib.error) as exc:
        raise ConfigError("Malformed or unsupported ZIP archive") from exc


def read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ConfigError("Expected a regular ZIP archive file")
        return unpack(stream.read(MAX_ARCHIVE + 1))
