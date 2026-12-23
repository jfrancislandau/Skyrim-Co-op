"""What friend.py's first page wants to know about this PC. Everything here only reads: Windows' protections are shown and
explained, never changed. Each function returns None (or an empty value) when Windows doesn't say."""
from __future__ import annotations

import ctypes
import re
import sys
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path


def _value(hive, key: str, name: str):
    try:
        with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as h:
            return winreg.QueryValueEx(h, name)[0]
    except OSError:
        return None


def windows() -> dict:
    """{"version": 10 or 11 (or what else it is), "arch": "x64", "arm64" or "x86"}: the PC's own, whatever Python this is."""
    v = sys.getwindowsversion()
    version = (11 if v.build >= 22000 else 10) if v.major == 10 else v.major
    native = wintypes.USHORT()
    try:
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.IsWow64Process2.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT))
        k.IsWow64Process2(k.GetCurrentProcess(), ctypes.byref(wintypes.USHORT()), ctypes.byref(native))
    except (OSError, AttributeError):  # Windows before 10
        pass
    return {"version": version, "arch": {0x8664: "x64", 0xAA64: "arm64", 0x14C: "x86"}.get(native.value) or
            ("x64" if sys.maxsize > 2 ** 32 else "x86")}


def smart_app_control() -> str | None:
    """"on", "trying" (Windows still watches and may turn it on by itself) or "off"; None before Windows 11."""
    state = _value(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\CI\Policy", "VerifiedAndReputablePolicyState")
    return {0: "off", 1: "on", 2: "trying"}.get(state)


def script_policy() -> str | None:
    """The PowerShell rule that a company or school set for this PC (it wins over -ExecutionPolicy Bypass), or None."""
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        on = _value(hive, r"SOFTWARE\Policies\Microsoft\Windows\PowerShell", "EnableScripts")
        if on is not None:
            return str(_value(hive, r"SOFTWARE\Policies\Microsoft\Windows\PowerShell", "ExecutionPolicy") or "Restricted") if on else "Restricted"
    return None


class _Adapter(ctypes.Structure):  # DXGI_ADAPTER_DESC1
    _fields_ = [("name", ctypes.c_wchar * 128), ("vendor", wintypes.UINT), ("device", wintypes.UINT), ("subsys", wintypes.UINT),
                ("revision", wintypes.UINT), ("memory", ctypes.c_size_t), ("system", ctypes.c_size_t), ("shared", ctypes.c_size_t),
                ("luid", ctypes.c_longlong), ("flags", wintypes.UINT)]


def graphics_card() -> tuple[str, int] | None:
    """(name, bytes of its own memory) of the card with the most memory. Asked from DirectX, as the game does: the
    registry also lists cards that are no longer in the PC."""
    def call(obj, slot, *args, types=()):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])(obj, *args)
    best = None
    try:
        factory, iid = ctypes.c_void_p(), (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)
        if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) < 0:
            return None
        for i in range(16):
            card, d = ctypes.c_void_p(), _Adapter()
            if call(factory, 12, i, ctypes.byref(card), types=(wintypes.UINT, ctypes.c_void_p)) != 0:  # EnumAdapters1
                break
            if call(card, 10, ctypes.byref(d), types=(ctypes.c_void_p,)) == 0 and not d.flags & 2:     # GetDesc1; 2: software
                if best is None or d.memory > best[1]:
                    best = d.name.strip(), d.memory
            call(card, 2)      # Release
        call(factory, 2)
    except (OSError, ValueError):
        pass
    return best


def program_version(exe: Path) -> str | None:
    """The version Windows shows for a program, like 1.7.104.0."""
    try:
        v = ctypes.WinDLL("version")
        size = v.GetFileVersionInfoSizeW(str(exe), None)
        data = ctypes.create_string_buffer(size)
        at, n = ctypes.c_void_p(), wintypes.UINT()
        if not size or not v.GetFileVersionInfoW(str(exe), 0, size, data) or \
                not v.VerQueryValueW(data, "\\", ctypes.byref(at), ctypes.byref(n)):
            return None
        f = ctypes.cast(at, ctypes.POINTER(wintypes.DWORD * 6)).contents
        return f"{f[2] >> 16}.{f[2] & 0xFFFF}.{f[3] >> 16}.{f[3] & 0xFFFF}"
    except OSError:
        return None


def steam_language(manifest: Path) -> str | None:
    """The language Steam installs a game in, from its appmanifest_<number>.acf."""
    try:
        text = manifest.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for block in ("MountedConfig", "UserConfig"):   # what is there now, else what is asked for
        m = re.search(rf'"{block}"\s*\{{[^}}]*"language"\s*"([^"]*)"', text, re.I)
        if m and m.group(1):
            return m.group(1).lower()
    return None


# "StateFlags" in the manifest. Valve doesn't write them down; SteamCMD's error messages and other people's tools agree.
_UPDATE_REQUIRED, _GAME_RUNNING, _UPDATE_PAUSED = 1 << 1, 1 << 6, 1 << 9
_AT_WORK = 1 << 8 | 1 << 10 | sum(1 << n for n in range(16, 24))   # update running, started, and its steps up to the copying


def steam_state(manifest: Path) -> str | None:
    """What Steam is doing with this game: "playing" (the game is open), "busy" (it downloads or updates it), "waiting" (an
    update is there that somebody has to start: paused, or Steam updates this game only when it is launched), else None."""
    try:
        m = re.search(r'"StateFlags"\s*"(\d+)"', manifest.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    flags = int(m.group(1)) if m else 0
    if flags & _GAME_RUNNING:
        return "playing"
    if flags & _UPDATE_PAUSED:
        return "waiting"
    return "busy" if flags & _AT_WORK else "waiting" if flags & _UPDATE_REQUIRED else None
