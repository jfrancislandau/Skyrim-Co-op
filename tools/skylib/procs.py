"""Windows processes: close Skyrim Together's leftover browser helpers (TPProcess.exe).

Skyrim Together's in-game browser (CEF) runs TPProcess.exe helpers from the Skyrim Together mod folder, and some
of them outlive the game. They keep that folder's files locked, so a build or an update that replaces the mod
fails halfway, and they keep writing the browser cache into MO2's overwrite. Only helpers whose program lies
inside the given folder are closed, and only while no Skyrim Together runs. Standard library only (ctypes): the
second player's Python has nothing else.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

HELPER = "tpprocess.exe"
STR_GAME = "skyrimtogether.exe"
GAMES = ("skyrimtogether.exe", "skyrimse.exe", "skse64_loader.exe")  # anything that runs the game

_SNAPPROCESS = 0x2
_QUERY = 0x1000          # PROCESS_QUERY_LIMITED_INFORMATION
_TERMINATE = 0x1
_SYNCHRONIZE = 0x100000


class _Entry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for f in (k.Process32FirstW, k.Process32NextW):
        f.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Entry))
        f.restype = wintypes.BOOL
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.OpenProcess.restype = wintypes.HANDLE
    k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                             ctypes.POINTER(wintypes.DWORD))
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k.TerminateProcess.restype = wintypes.BOOL
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.CloseHandle.restype = wintypes.BOOL
    return k


def processes() -> list[tuple[int, str]]:
    """(pid, program file name) of every running process; empty off Windows."""
    if os.name != "nt":
        return []
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(_SNAPPROCESS, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "listing processes failed")
    out = []
    try:
        e = _Entry()
        e.dwSize = ctypes.sizeof(_Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append((int(e.th32ProcessID), e.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def running(names=GAMES) -> list[tuple[int, str]]:
    """The running processes whose program file name is one of names (lower case)."""
    return [(pid, n) for pid, n in processes() if n.lower() in names]


def _inside(path: str, folder: Path) -> bool:
    p = os.path.normcase(os.path.realpath(path))
    f = os.path.normcase(os.path.realpath(folder)).rstrip("\\/")
    return p.startswith(f + os.sep)


def close_leftover_helpers(folder: Path, log=print, dry_run: bool = False) -> list[int]:
    """Close the TPProcess.exe helpers whose program lies inside folder, unless a Skyrim Together runs.

    Returns the pids it closed (with dry_run: would close). A helper it can't open or whose path it can't read
    is left alone."""
    if os.name != "nt":
        return []
    procs = processes()
    helpers = [pid for pid, n in procs if n.lower() == HELPER]
    if not helpers:
        return []
    if any(n.lower() == STR_GAME for _, n in procs):
        log("Skyrim Together is running: its browser helpers (TPProcess.exe) are left alone")
        return []
    k = _kernel32()
    closed = []
    for pid in helpers:
        h = k.OpenProcess(_QUERY | _TERMINATE | _SYNCHRONIZE, False, pid)
        if not h:
            continue  # gone, or not ours to open
        try:
            # the path is read through the same handle that is terminated, so a reused pid can't be hit
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) or not _inside(buf.value, folder):
                continue
            if dry_run:
                closed.append(pid)
            elif k.TerminateProcess(h, 1):
                k.WaitForSingleObject(h, 5000)  # its files are unlocked once it has really exited
                closed.append(pid)
        finally:
            k.CloseHandle(h)
    if closed:
        log(f"{'would close' if dry_run else 'closed'} {len(closed)} leftover Skyrim Together browser helper(s) (TPProcess.exe, pid "
            f"{', '.join(map(str, closed))})")
    return closed
