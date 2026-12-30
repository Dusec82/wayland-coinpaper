"""Pure-stdlib architecture checks for the native Layer Shell helper.

This module inspects only the first 64 bytes of an ELF64 little-endian ET_DYN
header. It never executes the inspected file, loads it with ctypes, invokes
ldd or any other external process, or imports Qt.

It is deliberately self-contained and side-effect free so that a future
pre-import architecture check in the standalone installer can duplicate this
small parser or load this single verified file without importing the rest of
the kit package. This is only a preliminary architecture check: runtime
loading, Qt/LayerShellQt ABI compatibility and Wayland compatibility checks
remain mandatory.
"""

from __future__ import annotations

import os
import platform
import struct

ARCH_X86_64 = "x86_64"
ARCH_AARCH64 = "aarch64"
SUPPORTED_ARCHITECTURES = (ARCH_X86_64, ARCH_AARCH64)
ELF_HEADER_SIZE = 64

_ELF_MAGIC = b"\x7fELF"
_ELF_CLASS_64 = 2
_ELF_DATA_LSB = 1
_ELF_VERSION_CURRENT = 1
_ELF_TYPE_ET_DYN = 3
_EM_X86_64 = 62
_EM_AARCH64 = 183
_ARCH_BY_MACHINE = {
    _EM_X86_64: ARCH_X86_64,
    _EM_AARCH64: ARCH_AARCH64,
}
_ARCH_ALIASES = {
    "x86_64": ARCH_X86_64,
    "x86-64": ARCH_X86_64,
    "amd64": ARCH_X86_64,
    "x64": ARCH_X86_64,
    "aarch64": ARCH_AARCH64,
    "arm64": ARCH_AARCH64,
}

__all__ = [
    "ARCH_AARCH64",
    "ARCH_X86_64",
    "ELF_HEADER_SIZE",
    "HelperArchError",
    "SUPPORTED_ARCHITECTURES",
    "elf_arch",
    "host_arch",
    "normalize_arch",
    "read_helper_arch",
    "verify_arch",
    "verify_helper_arch",
    "verify_helper_header",
]


class HelperArchError(ValueError):
    """Raised when a helper header or architecture value is invalid."""


def normalize_arch(value: str) -> str:
    """Return the canonical ``x86_64`` or ``aarch64`` name for an alias."""
    if not isinstance(value, str):
        raise HelperArchError(
            f"architecture must be a string, got {type(value).__name__}"
        )
    key = value.strip().lower()
    if not key:
        raise HelperArchError("architecture must not be empty")
    try:
        return _ARCH_ALIASES[key]
    except KeyError:
        supported = ", ".join(SUPPORTED_ARCHITECTURES)
        raise HelperArchError(
            f"unsupported architecture {value!r}; expected one of: {supported}"
        ) from None


def host_arch(machine: str | None = None) -> str:
    """Return the canonical host architecture.

    ``machine`` can be supplied by callers/tests; when omitted,
    ``platform.machine()`` is used. Only x86_64 and aarch64 aliases are
    accepted.
    """
    if machine is None:
        machine = platform.machine()
    return normalize_arch(machine)


def _header_bytes(header: bytes | bytearray | memoryview) -> bytes:
    if not isinstance(header, (bytes, bytearray, memoryview)):
        raise HelperArchError(
            "ELF header must be bytes-like, got "
            f"{type(header).__name__}"
        )
    data = bytes(header)
    if len(data) < ELF_HEADER_SIZE:
        raise HelperArchError(
            f"truncated ELF header: got {len(data)} bytes, "
            f"need {ELF_HEADER_SIZE}"
        )
    return data[:ELF_HEADER_SIZE]


def elf_arch(header: bytes | bytearray | memoryview) -> str:
    """Return the canonical architecture of an ELF64 LE ET_DYN header.

    Only the header is inspected; the helper is never executed or loaded.
    ``HelperArchError`` is raised for truncated/malformed headers and for
    ELF machine values other than x86_64 (62) or aarch64 (183).
    """
    data = _header_bytes(header)
    if data[:4] != _ELF_MAGIC:
        raise HelperArchError("not an ELF file: bad magic")
    if data[4] != _ELF_CLASS_64:
        raise HelperArchError(
            f"not an ELF64 file: EI_CLASS={data[4]}"
        )
    if data[5] != _ELF_DATA_LSB:
        raise HelperArchError(
            f"not a little-endian ELF file: EI_DATA={data[5]}"
        )
    if data[6] != _ELF_VERSION_CURRENT:
        raise HelperArchError(
            f"invalid ELF identification version: {data[6]}"
        )
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    e_version = struct.unpack_from("<I", data, 20)[0]
    e_ehsize = struct.unpack_from("<H", data, 52)[0]
    if e_type != _ELF_TYPE_ET_DYN:
        raise HelperArchError(
            f"helper ELF is not ET_DYN: e_type={e_type}"
        )
    if e_version != _ELF_VERSION_CURRENT:
        raise HelperArchError(
            f"invalid ELF version: e_version={e_version}"
        )
    if e_ehsize != ELF_HEADER_SIZE:
        raise HelperArchError(
            f"invalid ELF header size: e_ehsize={e_ehsize}, "
            f"expected {ELF_HEADER_SIZE}"
        )
    try:
        return _ARCH_BY_MACHINE[e_machine]
    except KeyError:
        raise HelperArchError(
            f"unsupported ELF machine {e_machine}; expected 62 "
            "(x86_64) or 183 (aarch64)"
        ) from None


def read_helper_arch(path: str | os.PathLike[str]) -> str:
    """Read only the ELF header from ``path`` and return its architecture.

    The file is opened read-only and is never executed or loaded. Header
    errors raise ``HelperArchError``; I/O errors propagate as ``OSError``.
    """
    with open(path, "rb") as stream:
        return elf_arch(stream.read(ELF_HEADER_SIZE))


def verify_arch(actual_arch: str, expected_arch: str) -> str:
    """Verify that an ELF architecture matches the expected architecture."""
    actual = normalize_arch(actual_arch)
    expected = normalize_arch(expected_arch)
    if actual != expected:
        raise HelperArchError(
            f"helper architecture mismatch: ELF is {actual}, "
            f"expected {expected}"
        )
    return actual


def verify_helper_header(
    header: bytes | bytearray | memoryview, expected_arch: str
) -> str:
    """Parse an ELF header and verify it matches ``expected_arch``."""
    return verify_arch(elf_arch(header), expected_arch)


def verify_helper_arch(
    path: str | os.PathLike[str], expected_arch: str
) -> str:
    """Read a helper header from ``path`` and verify ``expected_arch``."""
    return verify_arch(read_helper_arch(path), expected_arch)
