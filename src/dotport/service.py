"""Explicit detached UI lifecycle with a private, authenticated control channel."""

from contextlib import contextmanager
import fcntl
import hmac
import json
import os
import secrets
import select
import socket
import socketserver
import stat
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

from .config import APP_STATE, ConfigError, _read, _replace, _supported
from .diagnostics import configured, logger
from .server import DotPortServer

_RECORD = "service.json"
_START_TIMEOUT = 8
_STOP_TIMEOUT = 20


@contextmanager
def _lock(store, create=False):
    with store._state(directory=APP_STATE, create=create) as directory:
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT
        fd = os.open("service.lock", flags, 0o600, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not _supported(info) or stat.S_IMODE(info.st_mode) != 0o600:
            raise ConfigError("Service lock must be a private regular file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def _running(store):
    try:
        with _lock(store) as acquired:
            return not acquired
    except FileNotFoundError:
        return False


def _record(store):
    try:
        with store._state(directory=APP_STATE, create=False) as directory:
            saved = _read(directory, _RECORD, 4096)
        if saved is None or stat.S_IMODE(saved.info.st_mode) != 0o600:
            raise ValueError
        record = json.loads(saved.data)
        if record["version"] != 1:
            raise ValueError
        for key in ("ui", "control"):
            if type(record[key]) is not int or not 1 <= record[key] <= 65535:
                raise ValueError
        token = bytes.fromhex(record["token"])
        if len(token) != 32:
            raise ValueError
        return record, token
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ConfigError("Service is starting, stopping, or its private record is unreadable") from exc


def _proof(token, purpose, *nonces):
    return hmac.digest(token, purpose + b"".join(nonces), "sha256").hex().encode() + b"\n"


class _ControlHandler(socketserver.StreamRequestHandler):
    timeout = 2

    def handle(self):
        try:
            nonce = self.rfile.readline(66)
            if len(nonce) != 65 or not nonce.endswith(b"\n"):
                return
            challenge = secrets.token_hex(32).encode() + b"\n"
            token = self.server.token
            self.wfile.write(challenge + _proof(token, b"identify", nonce, challenge))
            command = self.rfile.readline(6)
            if command not in (b"ping\n", b"stop\n"):
                return
            proof = self.rfile.readline(66)
            if not hmac.compare_digest(proof, _proof(token, command, nonce, challenge)):
                return
            self.wfile.write(_proof(token, b"ack" + command, nonce, challenge))
            if command == b"stop\n":
                self.server.ui.shutdown()
        except OSError:
            pass


class _ControlServer(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        logger.warning("Service control connection failed")


def _contact(record, token, command):
    nonce = secrets.token_hex(32).encode() + b"\n"
    try:
        with socket.create_connection(("127.0.0.1", record["control"]), timeout=2) as conn:
            with conn.makefile("rb") as stream:
                conn.sendall(nonce)
                challenge = stream.readline(66)
                proof = stream.readline(66)
                if not hmac.compare_digest(proof, _proof(token, b"identify", nonce, challenge)):
                    raise ConfigError("Could not verify service identity")
                conn.sendall(command + _proof(token, command, nonce, challenge))
                if not hmac.compare_digest(stream.readline(66), _proof(token, b"ack" + command, nonce, challenge)):
                    raise ConfigError("Could not verify the service response")
    except OSError as exc:
        raise ConfigError("The service is not responding on its private control channel") from exc


def _start(store, port, verbose, persistent):
    if not 0 <= port <= 65535:
        raise ConfigError("Port must be between 0 and 65535")
    args = [sys.executable, "-m", "dotport.service", str(store.root), str(port),
            str(int(verbose)), str(int(persistent))]
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        with child.stdout as stream:
            if not select.select([stream], [], [], _START_TIMEOUT)[0]:
                raise ConfigError("Background UI did not report readiness")
            line = stream.readline(1024).decode().strip()
        if not line.startswith("http://127.0.0.1:"):
            raise ConfigError(line or "Background UI failed to start")
    except BaseException:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=_START_TIMEOUT)
        raise
    print(f"DotPort is running at {line}")


def manage(store, action, port=8765, verbose=False, persistent=False):
    if action == "start":
        _start(store, port, verbose, persistent)
        return
    if not _running(store):
        print("DotPort service is not running.")
        return
    record, token = _record(store)
    if action == "status":
        _contact(record, token, b"ping\n")
        print(f"DotPort is running at http://127.0.0.1:{record['ui']}")
        return
    _contact(record, token, b"stop\n")
    deadline = monotonic() + _STOP_TIMEOUT
    while _running(store):
        if monotonic() >= deadline:
            raise ConfigError("Timed out waiting for the service to stop")
        sleep(0.05)
    print("DotPort service stopped.")


def _serve(store, port):
    with _lock(store, create=True) as acquired:
        if not acquired:
            raise ConfigError("A DotPort service is already running for this root")
        try:
            ui = DotPortServer(store, port)
        except OSError as exc:
            raise ConfigError(f"Could not bind the background UI to loopback port {port}: {exc.strerror}") from exc
        with ui, _ControlServer(("127.0.0.1", 0), _ControlHandler) as control:
            control.ui = ui
            control.token = secrets.token_bytes(32)
            record = {"version": 1, "ui": ui.server_port, "control": control.server_address[1],
                      "token": control.token.hex()}
            with store._state(directory=APP_STATE) as directory:
                current = _read(directory, _RECORD, 4096)
                _replace(directory, _RECORD, json.dumps(record).encode(), 0o600, current)
            # Wait for ongoing UI requests during graceful shutdown.
            ui.daemon_threads = False
            listener = Thread(target=control.serve_forever, daemon=True)
            listener.start()
            try:
                logger.info("Background UI started")
                print(ui.origin, flush=True)
                with open(os.devnull, "wb") as sink:
                    os.dup2(sink.fileno(), sys.stdout.fileno())
                ui.serve_forever()
            finally:
                control.shutdown()
                listener.join()
                ui.server_close()
                with store._state(directory=APP_STATE, create=False) as directory:
                    os.unlink(_RECORD, dir_fd=directory)
                logger.info("Background UI stopped")


if __name__ == "__main__":
    from .config import ConfigStore

    try:
        root, port, verbose, persistent = sys.argv[1:]
        store = ConfigStore(root)
        with configured(store, bool(int(verbose)), bool(int(persistent))):
            _serve(store, int(port))
    except (OSError, ValueError) as exc:
        print(str(exc), flush=True)
        sys.exit(1)
