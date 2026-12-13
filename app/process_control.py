"""Suspend and resume a process tree.

Windows has no SIGSTOP. NtSuspendProcess / NtResumeProcess freeze every thread
in a process, and the tree walk reaches children such as node.exe. Linux tests
and a native Unix board use SIGSTOP / SIGCONT.
"""

from __future__ import annotations

import asyncio
import os
import signal
from typing import Optional


class PauseGate:
    """Cooperative pause. Clear it to hold a runner; set it to let the runner continue."""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._event.set()

    def pause(self) -> None:
        self._event.clear()

    def resume(self) -> None:
        self._event.set()

    async def wait(self) -> None:
        await self._event.wait()


def suspend_process_tree(roots: list[int]) -> bool:
    return _set_tree_suspended(roots, True)


def resume_process_tree(roots: list[int]) -> bool:
    return _set_tree_suspended(roots, False)


def _set_tree_suspended(roots: list[int], suspended: bool) -> bool:
    pids: list[int] = []
    seen: set[int] = set()
    for root in roots:
        for pid in _tree(root):
            if pid not in seen and pid > 0:
                seen.add(pid)
                pids.append(pid)
    changed = False
    for pid in pids:
        if _set_one(pid, suspended):
            changed = True
    return changed


def _tree(pid: int) -> list[int]:
    if pid <= 0:
        return []
    found = [pid]
    for child in _children(pid):
        found.extend(_tree(child))
    return found


def _children(pid: int) -> list[int]:
    if os.name == "nt":
        return _windows_children(pid)
    return _linux_children(pid)


def _linux_children(pid: int) -> list[int]:
    children: list[int] = []
    proc = "/proc"
    try:
        names = os.listdir(proc)
    except OSError:
        return children
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc, name, "stat"), "r", encoding="utf-8", errors="replace") as handle:
                stat = handle.read()
        except OSError:
            continue
        marker = stat.rfind(")")
        if marker < 0:
            continue
        parts = stat[marker + 2 :].split()
        if len(parts) < 2:
            continue
        try:
            ppid = int(parts[1])
        except ValueError:
            continue
        if ppid == pid:
            children.append(int(name))
    return children


def _windows_children(pid: int) -> list[int]:
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == ctypes.c_void_p(-1).value or snapshot == -1:
        return []
    entry = PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
    children: list[int] = []
    try:
        ok = kernel32.Process32First(snapshot, ctypes.byref(entry))
        while ok:
            if int(entry.th32ParentProcessID) == pid:
                children.append(int(entry.th32ProcessID))
            ok = kernel32.Process32Next(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return children


def _set_one(pid: int, suspended: bool) -> bool:
    if os.name == "nt":
        return _windows_set_one(pid, suspended)
    try:
        os.kill(pid, signal.SIGSTOP if suspended else signal.SIGCONT)
        return True
    except OSError:
        return False


def _windows_set_one(pid: int, suspended: bool) -> bool:
    import ctypes

    PROCESS_SUSPEND_RESUME = 0x0800
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
    if not handle:
        return False
    try:
        fn = ntdll.NtSuspendProcess if suspended else ntdll.NtResumeProcess
        status = int(fn(handle))
        return status == 0
    finally:
        kernel32.CloseHandle(handle)


def process_is_stopped(pid: int) -> Optional[bool]:
    """Linux-only helper for tests. None when the state cannot be read."""
    if os.name == "nt" or pid <= 0:
        return None
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("State:"):
            return line.split()[1] == "T"
    return None
