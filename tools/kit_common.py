"""Shared naming and ELF helper validation for install kit tools.

The helper validation reads ELF bytes and section headers only. It never
executes the helper, loads it with ctypes, or invokes external tools such as
ldd/readelf.
"""

from __future__ import annotations

import struct
import sys
import os
import stat
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from coinpaper_wayland import helper_arch
from coinpaper_wayland.delivery import (
    DeliveryError,
    KIT_NAME,
    KIT_VERSION,
    read_regular_file,
    sha256_bytes,
)

SUPPORTED_ARCHITECTURES = helper_arch.SUPPORTED_ARCHITECTURES
HELPER_DIRECTORY = ".local/coinpaper-wayland"
HELPER_PREFIX = "liblayershell_helper_"
HELPER_SOURCE_PATH = "coinpaper_wayland/native/layershell_helper.cpp"
REQUIRED_HELPER_NEEDED = (
    "libLayerShellQtInterface.so.6",
    "libQt6Gui.so.6",
    "libQt6Core.so.6",
)
REQUIRED_HELPER_VERSION = "Qt_6.12"
EXPORTED_HELPER_SYMBOL = "coinpaper_layer_shell_configure"

_SHELL_SYSTEM_PATH_PREFIXES = (
    "/lib",
    "/lib64",
    "/usr/lib",
    "/usr/lib64",
)
_BUILD_PATH_MARKERS = (
    "RUNNER_TEMP",
    "QT_ROOT",
    "WL_PREFIX",
    "LS_PREFIX",
    "ECM_PREFIX",
    "wayland-prefix",
    "layer-shell-qt-prefix",
    "ecm-prefix",
    "coinpaper-install-kit",
    "/tmp/",
    "/var/tmp/",
    "/home/",
    "/root/",
    "/opt/",
    "/usr/local/",
    "/runner/",
    "/workspace/",
    "/build/",
)


class KitCommonError(RuntimeError):
    """Raised when release naming or helper ELF validation fails."""


def host_arch() -> str:
    try:
        return helper_arch.host_arch()
    except helper_arch.HelperArchError as error:
        raise KitCommonError(
            f"cannot determine host architecture: {error}"
        ) from error


def normalize_arch(arch: str | None) -> str:
    if arch is None:
        return host_arch()
    if not isinstance(arch, str) or arch not in SUPPORTED_ARCHITECTURES:
        raise KitCommonError(
            f"unsupported architecture {arch!r}; expected x86_64 or aarch64"
        )
    return arch


def kit_root_name(arch: str) -> str:
    arch = normalize_arch(arch)
    if arch == helper_arch.ARCH_X86_64:
        return f"{KIT_NAME}-{KIT_VERSION}"
    return f"{KIT_NAME}-{KIT_VERSION}-{arch}"


def archive_name(arch: str) -> str:
    arch = normalize_arch(arch)
    if arch == helper_arch.ARCH_X86_64:
        return f"{KIT_NAME}-install-{KIT_VERSION}.zip"
    return f"{KIT_NAME}-install-{KIT_VERSION}-{arch}.zip"


def checksum_name(arch: str) -> str:
    return f"{archive_name(arch)}.sha256"


def public_kit_root_name() -> str:
    return f"{KIT_NAME}-{KIT_VERSION}"


def public_archive_name() -> str:
    return f"{KIT_NAME}-install-{KIT_VERSION}.zip"


def public_checksum_name() -> str:
    return f"{public_archive_name()}.sha256"


def helper_relative_path(source_bytes: bytes) -> str:
    digest = sha256_bytes(source_bytes)[:16]
    return f"{HELPER_DIRECTORY}/{HELPER_PREFIX}{digest}.so"


def _read_c_string(
    data: bytes,
    offset: int,
    label: str,
) -> str:
    if offset < 0 or offset >= len(data):
        raise KitCommonError(
            f"invalid {label}: string offset out of range"
        )
    end = data.find(b"\x00", offset)
    if end < 0:
        raise KitCommonError(f"invalid {label}: unterminated string")
    try:
        return data[offset:end].decode("utf-8")
    except UnicodeDecodeError as error:
        raise KitCommonError(
            f"invalid {label}: non-UTF-8 string"
        ) from error


def _parse_sections(data: bytes, label: str) -> list[dict]:
    if len(data) < 64:
        raise KitCommonError(f"invalid {label}: truncated ELF header")
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    (
        e_ehsize,
        _e_phentsize,
        _e_phnum,
        e_shentsize,
        e_shnum,
        e_shstrndx,
    ) = struct.unpack_from("<HHHHHH", data, 52)
    if (
        e_ehsize != 64
        or e_shentsize != 64
        or e_shnum == 0
        or e_shstrndx >= e_shnum
        or e_shoff == 0
        or e_shoff + e_shnum * e_shentsize > len(data)
    ):
        raise KitCommonError(
            f"invalid {label}: missing or malformed ELF section table"
        )
    sections: list[dict] = []
    for index in range(e_shnum):
        offset = e_shoff + index * e_shentsize
        (
            sh_name,
            sh_type,
            sh_flags,
            sh_addr,
            sh_offset,
            sh_size,
            sh_link,
            sh_info,
            sh_addralign,
            sh_entsize,
        ) = struct.unpack_from("<IIQQQQIIQQ", data, offset)
        if sh_type != 8 and sh_offset + sh_size > len(data):
            raise KitCommonError(
                f"invalid {label}: section {index} is outside ELF data"
            )
        sections.append(
            {
                "name": "",
                "name_offset": sh_name,
                "type": sh_type,
                "flags": sh_flags,
                "addr": sh_addr,
                "offset": sh_offset,
                "size": sh_size,
                "link": sh_link,
                "info": sh_info,
                "align": sh_addralign,
                "entsize": sh_entsize,
            }
        )
    string_section = sections[e_shstrndx]
    if string_section["offset"] + string_section["size"] > len(data):
        raise KitCommonError(
            f"invalid {label}: section name table is truncated"
        )
    string_table = data[
        string_section["offset"] :
        string_section["offset"] + string_section["size"]
    ]
    for section in sections:
        section["name"] = _read_c_string(
            string_table,
            section["name_offset"],
            f"{label} section name",
        )
    return sections


def _find_section(
    sections: list[dict],
    label: str,
    *,
    name: str | None = None,
    sh_type: int | None = None,
) -> dict:
    matches = [
        section
        for section in sections
        if (name is None or section["name"] == name)
        and (sh_type is None or section["type"] == sh_type)
    ]
    if not matches:
        expected = name if name is not None else f"type {sh_type:#x}"
        raise KitCommonError(
            f"invalid {label}: missing ELF section {expected}"
        )
    return matches[0]


def _string_data(
    data: bytes,
    section: dict,
    label: str,
) -> bytes:
    if section["type"] != 3:
        raise KitCommonError(
            f"invalid {label}: {section['name']} is not a string table"
        )
    return data[
        section["offset"] : section["offset"] + section["size"]
    ]


def _linked_string_section(
    sections: list[dict],
    section: dict,
    label: str,
) -> dict:
    link = section["link"]
    if 0 <= link < len(sections) and sections[link]["type"] == 3:
        return sections[link]
    try:
        return _find_section(sections, label, name=".dynstr")
    except KitCommonError:
        return _find_section(sections, label, sh_type=3)


def _dynamic_strings(
    data: bytes,
    sections: list[dict],
    label: str,
) -> tuple[list[str], list[str], list[str]]:
    dynamic = _find_section(
        sections, label, name=".dynamic", sh_type=6
    )
    dynstr_section = _linked_string_section(
        sections, dynamic, label
    )
    dynstr = _string_data(data, dynstr_section, label)
    dynamic_data = data[
        dynamic["offset"] : dynamic["offset"] + dynamic["size"]
    ]
    if len(dynamic_data) % 16 != 0:
        raise KitCommonError(
            f"invalid {label}: malformed dynamic section size"
        )
    needed: list[str] = []
    rpaths: list[str] = []
    runpaths: list[str] = []
    terminated = False
    for offset in range(0, len(dynamic_data), 16):
        tag, value = struct.unpack_from("<qQ", dynamic_data, offset)
        if tag == 0:
            terminated = True
            break
        if tag == 1:
            needed.append(
                _read_c_string(
                    dynstr, value, f"{label} DT_NEEDED"
                )
            )
        elif tag == 15:
            rpaths.append(
                _read_c_string(
                    dynstr, value, f"{label} DT_RPATH"
                )
            )
        elif tag == 29:
            runpaths.append(
                _read_c_string(
                    dynstr, value, f"{label} DT_RUNPATH"
                )
            )
    if not terminated:
        raise KitCommonError(
            f"invalid {label}: dynamic section has no DT_NULL terminator"
        )
    return needed, rpaths, runpaths


def _version_requirements(
    data: bytes,
    sections: list[dict],
    label: str,
) -> list[str]:
    version_section = _find_section(
        sections, label, name=".gnu.version_r"
    )
    string_section = _linked_string_section(
        sections, version_section, label
    )
    strings = _string_data(data, string_section, label)
    payload = data[
        version_section["offset"] :
        version_section["offset"] + version_section["size"]
    ]
    names: list[str] = []
    offset = 0
    visited = 0
    while True:
        visited += 1
        if visited > 4096:
            raise KitCommonError(
                f"invalid {label}: cyclic version requirement table"
            )
        if offset + 16 > len(payload):
            raise KitCommonError(
                f"invalid {label}: truncated .gnu.version_r entry"
            )
        (
            vn_version,
            vn_cnt,
            _vn_file,
            vn_aux,
            vn_next,
        ) = struct.unpack_from("<HHIII", payload, offset)
        if vn_version != 1:
            raise KitCommonError(
                f"invalid {label}: unsupported version need version "
                f"{vn_version}"
            )
        aux_offset = offset + vn_aux
        for _ in range(vn_cnt):
            if aux_offset + 16 > len(payload):
                raise KitCommonError(
                    f"invalid {label}: truncated version need auxiliary entry"
                )
            (
                _vna_hash,
                _vna_flags,
                _vna_other,
                vna_name,
                vna_next,
            ) = struct.unpack_from("<IHHII", payload, aux_offset)
            names.append(
                _read_c_string(
                    strings, vna_name, f"{label} version requirement"
                )
            )
            if vna_next == 0:
                break
            aux_offset += vna_next
        if vn_next == 0:
            break
        offset += vn_next
    return names


def _exported_symbols(
    data: bytes,
    sections: list[dict],
    label: str,
    symbol_name: str,
) -> list[tuple[int, int, int, int]]:
    dynsym = _find_section(sections, label, name=".dynsym")
    string_section = _linked_string_section(sections, dynsym, label)
    strings = _string_data(data, string_section, label)
    entsize = dynsym["entsize"] or 24
    if entsize != 24 or dynsym["size"] % entsize != 0:
        raise KitCommonError(
            f"invalid {label}: malformed .dynsym table"
        )
    payload = data[
        dynsym["offset"] : dynsym["offset"] + dynsym["size"]
    ]
    matches: list[tuple[int, int, int, int]] = []
    for offset in range(0, len(payload), entsize):
        (
            st_name,
            st_info,
            _st_other,
            st_shndx,
            st_value,
            _st_size,
        ) = struct.unpack_from("<IBBHQQ", payload, offset)
        name = _read_c_string(
            strings, st_name, f"{label} symbol name"
        )
        if name != symbol_name:
            continue
        bind = st_info >> 4
        symbol_type = st_info & 0x0F
        if bind != 1 or symbol_type != 2 or st_shndx == 0:
            raise KitCommonError(
                f"{label} has invalid export for {symbol_name}: "
                f"bind={bind}, type={symbol_type}, section={st_shndx}"
            )
        matches.append((bind, symbol_type, st_shndx, st_value))
    return matches


def _validate_rpath_entries(
    entries: list[str],
    label: str,
) -> None:
    for value in entries:
        for entry in value.split(":"):
            if not entry:
                raise KitCommonError(
                    f"{label} has empty RPATH/RUNPATH entry"
                )
            if entry.startswith("$ORIGIN"):
                continue
            if any(marker in entry for marker in _BUILD_PATH_MARKERS):
                raise KitCommonError(
                    f"{label} has build-environment RPATH/RUNPATH "
                    f"entry: {entry!r}"
                )
            if entry in _SHELL_SYSTEM_PATH_PREFIXES or entry.startswith(
                tuple(f"{prefix}/" for prefix in _SHELL_SYSTEM_PATH_PREFIXES)
            ):
                continue
            raise KitCommonError(
                f"{label} has build-environment RPATH/RUNPATH "
                f"entry: {entry!r}"
            )


def validate_helper_bytes(
    data: bytes,
    *,
    expected_arch: str,
    label: str = "Layer Shell helper",
) -> str:
    expected = normalize_arch(expected_arch)
    try:
        actual = helper_arch.elf_arch(data)
    except helper_arch.HelperArchError as error:
        raise KitCommonError(
            f"invalid {label} ELF header: {error}"
        ) from error
    if actual != expected:
        raise KitCommonError(
            f"{label} architecture mismatch: ELF is {actual}, "
            f"expected {expected}"
        )
    sections = _parse_sections(data, label)
    needed, rpaths, runpaths = _dynamic_strings(
        data, sections, label
    )
    missing_needed = [
        name for name in REQUIRED_HELPER_NEEDED if name not in needed
    ]
    if missing_needed:
        raise KitCommonError(
            f"{label} is missing required NEEDED libraries: "
            f"{', '.join(missing_needed)} "
            f"(found: {', '.join(sorted(needed))})"
        )
    qt5_needed = sorted(name for name in needed if "Qt5" in name)
    if qt5_needed:
        raise KitCommonError(
            f"{label} must not depend on Qt5 libraries: "
            f"{', '.join(qt5_needed)}"
        )
    _validate_rpath_entries(rpaths, f"{label} RPATH")
    _validate_rpath_entries(runpaths, f"{label} RUNPATH")
    version_names = _version_requirements(data, sections, label)
    if REQUIRED_HELPER_VERSION not in version_names:
        raise KitCommonError(
            f"{label} is missing {REQUIRED_HELPER_VERSION} symbol "
            "version requirement"
        )
    matches = _exported_symbols(
        data, sections, label, EXPORTED_HELPER_SYMBOL
    )
    if len(matches) != 1:
        raise KitCommonError(
            f"{label} must export {EXPORTED_HELPER_SYMBOL} exactly once "
            f"(found {len(matches)})"
        )
    return actual


def read_helper_file(
    path: Path,
    *,
    expected_arch: str,
    label: str = "Layer Shell helper",
) -> bytes:
    helper_path = Path(path)
    _check_helper_path_components(helper_path, label)
    try:
        data = read_regular_file(helper_path, label)
    except DeliveryError as error:
        raise KitCommonError(str(error)) from error
    validate_helper_bytes(
        data,
        expected_arch=expected_arch,
        label=f"{label} {helper_path}",
    )
    return data


def _check_helper_path_components(path: Path, label: str) -> None:
    raw = Path(path)
    if ".." in raw.parts:
        raise KitCommonError(
            f"{label} path must not contain '..': {path}"
        )
    absolute = raw if raw.is_absolute() else Path.cwd() / raw
    parts = absolute.parts
    if not parts:
        raise KitCommonError(f"cannot read {label} {path}: empty path")
    current = Path(parts[0]) if absolute.anchor else Path()
    start = 1 if absolute.anchor else 0
    for index, part in enumerate(parts[start:], start=start):
        current = current / part
        try:
            info = os.lstat(current)
        except OSError as error:
            raise KitCommonError(
                f"cannot read {label} {path}: {error}"
            ) from error
        if stat.S_ISLNK(info.st_mode):
            raise KitCommonError(
                f"{label} path must not contain a symbolic link: "
                f"{current}"
            )
        if index != len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise KitCommonError(
                f"{label} path parent is not a directory: {current}"
            )
