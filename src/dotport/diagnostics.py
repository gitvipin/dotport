"""Private, opt-in operational logging."""

from contextlib import contextmanager
import logging
import os
import stat

from .config import APP_STATE, ConfigError, _DIRECTORY, _supported

logger = logging.getLogger("dotport")
logger.addHandler(logging.NullHandler())
logger.propagate = False


class PrivateLog(logging.Handler):
    """Rotate one previous log while serializing writers across processes."""

    max_bytes = 256 * 1024

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.failed = False
        with store._state(directory=APP_STATE) as state:
            try:
                os.mkdir("logs", 0o700, dir_fd=state)
            except FileExistsError:
                pass
        with self._directory() as directory:
            os.close(self._open_log(directory))

    @contextmanager
    def _directory(self):
        with self.store._state(directory=APP_STATE, create=False) as state:
            directory = os.open("logs", _DIRECTORY, dir_fd=state)
            try:
                info = os.fstat(directory)
                if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                    raise ConfigError("Log directory must be owned by you with mode 0700")
                yield directory
            finally:
                os.close(directory)

    @staticmethod
    def _open_log(directory):
        fd = os.open("dotport.log", os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK |
                     os.O_CREAT | os.O_APPEND, 0o600, dir_fd=directory)
        info = os.fstat(fd)
        if not _supported(info) or stat.S_IMODE(info.st_mode) != 0o600:
            os.close(fd)
            raise ConfigError("Log file must be a private regular file")
        return fd

    def emit(self, record):
        if self.failed:
            return
        try:
            data = (self.format(record) + "\n").encode("utf-8")
            with self._directory() as directory:
                fd = self._open_log(directory)
                with os.fdopen(fd, "ab") as stream:
                    rotate = os.fstat(fd).st_size + len(data) > self.max_bytes
                    if not rotate:
                        stream.write(data)
                if rotate:
                    os.replace("dotport.log", "dotport.log.1", src_dir_fd=directory, dst_dir_fd=directory)
                    with os.fdopen(self._open_log(directory), "ab") as stream:
                        stream.write(data)
        except (ConfigError, OSError):
            self.failed = True


@contextmanager
def configured(store, verbose, persistent):
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handlers = []
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        if verbose:
            stderr = logging.StreamHandler()
            stderr.setLevel(logging.DEBUG)
            handlers.append(stderr)
        if persistent:
            file_log = PrivateLog(store)
            file_log.setLevel(logging.DEBUG if verbose else logging.INFO)
            handlers.append(file_log)
        for handler in handlers:
            handler.setFormatter(formatter)
            logger.addHandler(handler)
        yield
    finally:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(previous_level)
