"""Single-instance lock and local control socket for the Wayland app."""

from __future__ import annotations

import fcntl
import os
import socket
import tempfile
import time
from collections.abc import Callable
from pathlib import Path


class InstanceError(RuntimeError):
    """Raised when the single-instance or control socket operation fails."""


def default_runtime_dir(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    runtime = env.get("XDG_RUNTIME_DIR", "").strip()
    if runtime and Path(runtime).is_absolute():
        return Path(runtime)
    return Path(tempfile.gettempdir()) / f"coinpaper-wayland-{os.getuid()}"


def default_socket_path(env: dict[str, str] | None = None) -> Path:
    return default_runtime_dir(env) / "coinpaper-wayland.sock"


class SingleInstance:
    """Hold an exclusive lock and serve commands over a Unix socket."""

    def __init__(
        self,
        *,
        socket_path: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.socket_path = (
            Path(socket_path)
            if socket_path is not None
            else default_socket_path(env)
        )
        self.lock_path = self.socket_path.with_name(
            self.socket_path.name + ".lock"
        )
        self._lock_fd: int | None = None
        self._server: socket.socket | None = None
        self._notifier = None
        self._handler: Callable[[str], str] | None = None

    def acquire(self) -> bool:
        try:
            self.socket_path.parent.mkdir(
                mode=0o700, parents=True, exist_ok=True
            )
        except OSError as error:
            raise InstanceError(
                f"cannot create runtime directory: {error}"
            ) from error
        try:
            descriptor = os.open(
                self.lock_path,
                os.O_RDWR | os.O_CREAT,
                0o600,
            )
        except OSError as error:
            raise InstanceError(f"cannot open instance lock: {error}") from error
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(descriptor)
            return False
        except OSError as error:
            os.close(descriptor)
            raise InstanceError(f"cannot lock instance file: {error}") from error
        self._lock_fd = descriptor
        try:
            self.socket_path.unlink(missing_ok=True)
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                server.bind(str(self.socket_path))
                os.chmod(self.socket_path, 0o600)
                server.listen(8)
                server.setblocking(False)
            except OSError:
                server.close()
                raise
            self._server = server
        except OSError as error:
            self.release()
            raise InstanceError(
                f"cannot bind control socket {self.socket_path}: {error}"
            ) from error
        return True

    def start_qt_server(
        self, handler: Callable[[str], str], parent=None
    ) -> None:
        if self._server is None:
            raise InstanceError("instance lock is not acquired")
        from PySide6.QtCore import QSocketNotifier

        self._handler = handler
        notifier = QSocketNotifier(
            self._server.fileno(), QSocketNotifier.Type.Read, parent
        )
        notifier.activated.connect(self._accept)
        self._notifier = notifier

    def _accept(self, *_args) -> None:
        server = self._server
        if server is None:
            return
        while True:
            try:
                connection, _ = server.accept()
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            try:
                connection.settimeout(1.0)
                data = b""
                while b"\n" not in data and len(data) < 4096:
                    chunk = connection.recv(1024)
                    if not chunk:
                        break
                    data += chunk
                line = (
                    data.decode("utf-8", "replace").splitlines()[0].strip()
                    if data
                    else ""
                )
                if self._handler is None:
                    response = "ERR no handler"
                else:
                    try:
                        response = self._handler(line)
                    except Exception as error:
                        response = f"ERR {error}"
                connection.sendall(
                    (str(response) + "\n").encode("utf-8")
                )
            except OSError:
                pass
            finally:
                try:
                    connection.close()
                except OSError:
                    pass

    def release(self) -> None:
        notifier = self._notifier
        self._notifier = None
        if notifier is not None:
            try:
                notifier.setEnabled(False)
                notifier.deleteLater()
            except Exception:
                pass
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        try:
            self.socket_path.unlink(missing_ok=True)
        except OSError:
            pass
        if self._lock_fd is not None:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._lock_fd)
            except OSError:
                pass
            self._lock_fd = None
        self._handler = None

    @property
    def held(self) -> bool:
        return self._lock_fd is not None


def send_command(
    command: str,
    *,
    socket_path: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float = 2.0,
    retry: float = 0.5,
) -> str:
    path = (
        Path(socket_path)
        if socket_path is not None
        else default_socket_path(env)
    )
    deadline = time.monotonic() + retry
    last_error: OSError | None = None
    while True:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(timeout)
                client.connect(str(path))
                client.sendall((command.strip() + "\n").encode("utf-8"))
                data = b""
                while b"\n" not in data and len(data) < 65536:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            return data.decode("utf-8", "replace").splitlines()[0].strip()
        except OSError as error:
            last_error = error
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
    raise InstanceError(
        f"Coinpaper Wayland is not running ({path}): {last_error}"
    )
