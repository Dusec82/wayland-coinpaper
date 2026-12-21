"""Single-instance lock and local control socket for the Wayland app."""

from __future__ import annotations

import errno
import fcntl
import math
import os
import socket
import stat
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

CLIENT_TIMEOUT_SECONDS = 1.0


class InstanceError(RuntimeError):
    """Raised when the single-instance or control socket operation fails."""


class InstanceTimeoutError(InstanceError):
    """Raised when a running app does not answer within the IPC timeout."""


class _Client:
    __slots__ = (
        "socket",
        "read_notifier",
        "write_notifier",
        "buffer",
        "response",
        "offset",
        "closed",
        "timer",
    )

    def __init__(self, connection: socket.socket) -> None:
        self.socket = connection
        self.read_notifier = None
        self.write_notifier = None
        self.buffer = bytearray()
        self.response: bytes | None = None
        self.offset = 0
        self.closed = False
        self.timer = None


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
        client_timeout: float = CLIENT_TIMEOUT_SECONDS,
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
        self._qt_parent = None
        self._clients: set[_Client] = set()
        self._socket_identity: tuple[int, int] | None = None
        timeout = float(client_timeout)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("client_timeout must be positive and finite")
        self._client_timeout = timeout

    def _check_socket_directory(self) -> None:
        """Require an owner-only 0700 socket directory."""
        directory = self.socket_path.parent
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = os.lstat(directory)
        except OSError as error:
            raise InstanceError(
                f"cannot prepare socket directory {directory}: {error}"
            ) from error
        if not stat.S_ISDIR(info.st_mode):
            raise InstanceError(
                f"socket directory is not a directory: {directory}"
            )
        if info.st_uid != os.getuid():
            raise InstanceError(
                f"socket directory is not owned by this user: {directory}"
            )
        mode = stat.S_IMODE(info.st_mode)
        if mode != 0o700:
            raise InstanceError(
                "socket directory permissions must be 0700, "
                f"got {mode:04o}: {directory}"
            )

    def _check_socket_path_not_foreign(self) -> None:
        """Refuse to touch anything at the socket path that is not a socket."""
        try:
            info = os.lstat(self.socket_path)
        except FileNotFoundError:
            return
        except OSError as error:
            raise InstanceError(
                f"cannot inspect socket path {self.socket_path}: {error}"
            ) from error
        if not stat.S_ISSOCK(info.st_mode):
            raise InstanceError(
                "refusing to replace non-socket path: "
                f"{self.socket_path}"
            )

    def _remove_stale_socket(self) -> None:
        """Remove only an abandoned socket owned by this user."""
        try:
            info = os.lstat(self.socket_path)
        except FileNotFoundError:
            return
        except OSError as error:
            raise InstanceError(
                f"cannot inspect socket path {self.socket_path}: {error}"
            ) from error
        if not stat.S_ISSOCK(info.st_mode):
            raise InstanceError(
                "refusing to replace non-socket path: "
                f"{self.socket_path}"
            )
        if info.st_uid != os.getuid():
            raise InstanceError(
                f"refusing socket not owned by this user: {self.socket_path}"
            )
        identity = (info.st_dev, info.st_ino)
        try:
            with socket.socket(
                socket.AF_UNIX, socket.SOCK_STREAM
            ) as probe:
                probe.settimeout(0.2)
                try:
                    probe.connect(str(self.socket_path))
                except FileNotFoundError:
                    return
                except OSError as error:
                    if error.errno == errno.ENOENT:
                        return
                    if error.errno != errno.ECONNREFUSED:
                        raise InstanceError(
                            "refusing to replace active or unknown socket: "
                            f"{self.socket_path}: {error}"
                        ) from error
                else:
                    raise InstanceError(
                        f"control socket is already in use: {self.socket_path}"
                    )
        except OSError as error:
            raise InstanceError(
                f"cannot inspect existing socket {self.socket_path}: {error}"
            ) from error
        try:
            current = os.lstat(self.socket_path)
        except FileNotFoundError:
            return
        if (
            not stat.S_ISSOCK(current.st_mode)
            or (current.st_dev, current.st_ino) != identity
        ):
            raise InstanceError(
                f"socket path changed while preparing: {self.socket_path}"
            )
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise InstanceError(
                f"cannot remove stale socket {self.socket_path}: {error}"
            ) from error

    def acquire(self) -> bool:
        self._check_socket_directory()
        # Check before creating the lock file so a bogus path has no side effect.
        self._check_socket_path_not_foreign()
        flags = (
            os.O_RDWR
            | os.O_CREAT
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            descriptor = os.open(self.lock_path, flags, 0o600)
        except OSError as error:
            raise InstanceError(
                f"cannot open instance lock: {error}"
            ) from error
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(descriptor)
            return False
        except OSError as error:
            os.close(descriptor)
            raise InstanceError(
                f"cannot lock instance file: {error}"
            ) from error
        self._lock_fd = descriptor
        try:
            self._remove_stale_socket()
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                server.bind(str(self.socket_path))
                info = os.lstat(self.socket_path)
                if not stat.S_ISSOCK(info.st_mode):
                    raise InstanceError(
                        "socket path is not a Unix socket after bind: "
                        f"{self.socket_path}"
                    )
                self._socket_identity = (info.st_dev, info.st_ino)
                os.chmod(self.socket_path, 0o600)
                server.listen(8)
                server.setblocking(False)
            except Exception:
                server.close()
                raise
            self._server = server
        except Exception as error:
            self.release()
            if isinstance(error, InstanceError):
                raise
            if isinstance(error, OSError):
                raise InstanceError(
                    "cannot bind control socket "
                    f"{self.socket_path}: {error}"
                ) from error
            raise
        return True

    def start_qt_server(
        self, handler: Callable[[str], str], parent=None
    ) -> None:
        if self._server is None:
            raise InstanceError("instance lock is not acquired")
        from PySide6.QtCore import QSocketNotifier

        self._handler = handler
        self._qt_parent = parent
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
            client = _Client(connection)
            try:
                connection.setblocking(False)
                from PySide6.QtCore import QSocketNotifier, QTimer

                client.read_notifier = QSocketNotifier(
                    connection.fileno(),
                    QSocketNotifier.Type.Read,
                    self._qt_parent,
                )
                client.write_notifier = QSocketNotifier(
                    connection.fileno(),
                    QSocketNotifier.Type.Write,
                    self._qt_parent,
                )
                client.timer = QTimer(self._qt_parent)
                client.timer.setSingleShot(True)
                client.timer.timeout.connect(
                    lambda item=client: self._on_client_timeout(item)
                )
            except Exception:
                for notifier in (
                    client.read_notifier,
                    client.write_notifier,
                ):
                    if notifier is not None:
                        try:
                            notifier.setEnabled(False)
                            notifier.deleteLater()
                        except Exception:
                            pass
                if client.timer is not None:
                    try:
                        client.timer.deleteLater()
                    except Exception:
                        pass
                connection.close()
                continue
            client.write_notifier.setEnabled(False)
            client.read_notifier.activated.connect(
                lambda *_args, item=client: self._on_client_read(item)
            )
            client.write_notifier.activated.connect(
                lambda *_args, item=client: self._on_client_write(item)
            )
            self._clients.add(client)
            client.timer.start(max(1, int(self._client_timeout * 1000)))

    def _on_client_timeout(self, client: _Client) -> None:
        if not client.closed:
            self._close_client(client)

    def _on_client_read(self, client: _Client, *_args) -> None:
        if client.closed:
            return
        try:
            chunk = client.socket.recv(4096)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self._close_client(client)
            return
        if not chunk:
            if client.buffer.strip():
                line = (
                    bytes(client.buffer)
                    .decode("utf-8", "replace")
                    .splitlines()[0]
                    .strip()
                )
                self._dispatch(client, line)
            else:
                self._close_client(client)
            return
        client.buffer.extend(chunk)
        if len(client.buffer) > 4096:
            self._queue_response(client, "ERR command too large")
            return
        if b"\n" in client.buffer:
            raw = bytes(client.buffer).split(b"\n", 1)[0]
            self._dispatch(
                client, raw.decode("utf-8", "replace").strip()
            )

    def _dispatch(self, client: _Client, line: str) -> None:
        if client.closed or client.response is not None:
            return
        if client.read_notifier is not None:
            client.read_notifier.setEnabled(False)
        if self._handler is None:
            response = "ERR no handler"
        else:
            try:
                response = self._handler(line)
            except Exception as error:
                response = f"ERR {error}"
        self._queue_response(client, str(response))

    def _queue_response(self, client: _Client, response: str) -> None:
        if client.closed:
            return
        if client.read_notifier is not None:
            client.read_notifier.setEnabled(False)
        client.response = (response + "\n").encode("utf-8")
        client.offset = 0
        self._flush_write(client)

    def _flush_write(self, client: _Client) -> None:
        if client.closed or client.response is None:
            return
        while client.offset < len(client.response):
            try:
                sent = client.socket.send(
                    client.response[client.offset:]
                )
            except (BlockingIOError, InterruptedError):
                if client.write_notifier is not None:
                    client.write_notifier.setEnabled(True)
                return
            except OSError:
                self._close_client(client)
                return
            if sent <= 0:
                self._close_client(client)
                return
            client.offset += sent
        self._close_client(client)

    def _on_client_write(self, client: _Client, *_args) -> None:
        if client.closed or client.response is None:
            return
        self._flush_write(client)

    def _close_client(self, client: _Client) -> None:
        if client.closed:
            return
        client.closed = True
        self._clients.discard(client)
        for notifier in (client.read_notifier, client.write_notifier):
            if notifier is not None:
                try:
                    notifier.setEnabled(False)
                    notifier.deleteLater()
                except Exception:
                    pass
        if client.timer is not None:
            try:
                client.timer.stop()
                client.timer.deleteLater()
            except Exception:
                pass
            client.timer = None
        try:
            client.socket.close()
        except OSError:
            pass

    def _close_clients(self) -> None:
        for client in list(self._clients):
            self._close_client(client)

    def release(self) -> None:
        self._close_clients()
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
        identity = self._socket_identity
        self._socket_identity = None
        if identity is not None:
            try:
                info = os.lstat(self.socket_path)
            except OSError:
                info = None
            if (
                info is not None
                and stat.S_ISSOCK(info.st_mode)
                and (info.st_dev, info.st_ino) == identity
            ):
                try:
                    os.unlink(self.socket_path)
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
        self._qt_parent = None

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
    timeout_value = float(timeout)
    if not math.isfinite(timeout_value) or timeout_value <= 0:
        raise ValueError("timeout must be positive and finite")
    retry_value = float(retry)
    if not math.isfinite(retry_value) or retry_value < 0:
        raise ValueError("retry must be a non-negative finite number")
    deadline = time.monotonic() + retry_value
    last_error: OSError | None = None
    while True:
        with socket.socket(
            socket.AF_UNIX, socket.SOCK_STREAM
        ) as client:
            client.settimeout(timeout_value)
            try:
                client.connect(str(path))
            except TimeoutError as error:
                raise InstanceTimeoutError(
                    f"Coinpaper Wayland IPC timeout: timed out after "
                    f"{timeout_value:g}s while connecting ({path})"
                ) from error
            except OSError as error:
                last_error = error
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
                continue
            try:
                client.sendall((command.strip() + "\n").encode("utf-8"))
            except TimeoutError as error:
                raise InstanceTimeoutError(
                    f"Coinpaper Wayland IPC timeout: timed out after "
                    f"{timeout_value:g}s while sending a command ({path})"
                ) from error
            except OSError as error:
                raise InstanceError(
                    f"Coinpaper Wayland IPC connection failed "
                    f"({path}): {error}"
                ) from error
            data = b""
            while b"\n" not in data and len(data) < 65536:
                try:
                    chunk = client.recv(4096)
                except TimeoutError as error:
                    raise InstanceTimeoutError(
                        f"Coinpaper Wayland IPC timeout: timed out after "
                        f"{timeout_value:g}s waiting for a response "
                        f"({path})"
                    ) from error
                except OSError as error:
                    raise InstanceError(
                        f"Coinpaper Wayland IPC connection failed "
                        f"({path}): {error}"
                    ) from error
                if not chunk:
                    break
                data += chunk
            if not data:
                raise InstanceError(
                    "Coinpaper Wayland closed the IPC connection "
                    f"without a response ({path})"
                )
            return data.decode("utf-8", "replace").splitlines()[0].strip()
    raise InstanceError(
        f"Coinpaper Wayland is not running ({path}): {last_error}"
    )
