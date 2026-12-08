"""Locking a process down before it reads untrusted input (Security AV-1).

``restrict()`` stops the calling process from ever gaining privileges
(``PR_SET_NO_NEW_PRIVS``) and puts it in a Landlock domain without a single
rule. From then on it can open no file or directory, list none, create or
remove nothing and start no program, whatever the file modes say: secrets,
configuration and media are out of reach. With Landlock ABI 4 (Linux 6.7)
it can also neither bind nor connect a TCP socket, so the database and
Valkey are out of reach too; ABI 6 (Linux 6.12) also keeps it from
signalling processes outside the domain and from abstract UNIX sockets.
File descriptors it already holds, such as standard input and output, keep
working. The lock cannot be lifted and holds for every child.

Landlock needs no privileges, only a kernel that has it enabled (Linux 5.13
or newer with ``landlock`` in the boot's LSM list). Container runtimes allow
its system calls (Docker since 20.10.18). Where it is missing,
``SandboxUnavailableError``: callers refuse the work instead of doing it
unlocked.

Only the standard library is imported here, so a locked-down child process
can import this module without loading anything else of FRAMEHALL.
"""

from __future__ import annotations

import ctypes
import os
import signal
import sys
from typing import Final

# System call numbers: the same on amd64 and arm64 (the generic table).
_CREATE_RULESET: Final = 444
_RESTRICT_SELF: Final = 446
_CREATE_RULESET_VERSION: Final = 1 << 0
_PR_SET_PDEATHSIG: Final = 1
_PR_SET_NO_NEW_PRIVS: Final = 38

# Filesystem rights handled, by the ABI that added them: execute, write,
# read, read directories, remove, make (char, dir, regular, socket, FIFO,
# block, symlink) in ABI 1, refer (link and rename) in 2, truncate in 3,
# device ioctl in 5.
_FS_RIGHTS: Final = ((1, (1 << 13) - 1), (2, 1 << 13), (3, 1 << 14), (5, 1 << 15))
_NET_ABI: Final = 4
_NET_TCP: Final = (1 << 0) | (1 << 1)  # bind and connect
_SCOPE_ABI: Final = 6
_SCOPES: Final = (1 << 0) | (1 << 1)  # abstract UNIX sockets, signals
# The oldest ABI accepted: files are what matters most (secrets on disk).
MIN_ABI: Final = 1


class SandboxUnavailableError(RuntimeError):
    """This kernel cannot lock the process down (no Landlock)."""


class _RulesetAttr(ctypes.Structure):
    _fields_ = (
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    )


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def landlock_abi() -> int:
    """The Landlock ABI version of this kernel; 0 when there is none."""
    if not sys.platform.startswith("linux"):
        return 0
    syscall = _libc().syscall
    syscall.restype = ctypes.c_long
    version = syscall(
        ctypes.c_long(_CREATE_RULESET),
        ctypes.c_void_p(None),
        ctypes.c_size_t(0),
        ctypes.c_uint32(_CREATE_RULESET_VERSION),
    )
    return max(int(version), 0)


def _rights(abi: int) -> _RulesetAttr:
    fs = 0
    for since, rights in _FS_RIGHTS:
        if abi >= since:
            fs |= rights
    net = _NET_TCP if abi >= _NET_ABI else 0
    scoped = _SCOPES if abi >= _SCOPE_ABI else 0
    # The kernel takes the larger structure when the fields it does not know are 0.
    return _RulesetAttr(fs, net, scoped)


def _check(result: int, what: str) -> None:
    if result < 0:
        number = ctypes.get_errno()
        raise SandboxUnavailableError(f"{what}: {os.strerror(number)}")


def restrict() -> int:
    """Lock the calling process down for good; returns the Landlock ABI used.

    Raises ``SandboxUnavailableError`` when the kernel has no Landlock (the
    process is then unchanged apart from ``no_new_privs``).
    """
    abi = landlock_abi()
    if abi < MIN_ABI:
        msg = "Landlock is not available"
        raise SandboxUnavailableError(msg)
    libc = _libc()
    libc.prctl.restype = ctypes.c_int
    _check(
        libc.prctl(
            ctypes.c_int(_PR_SET_NO_NEW_PRIVS),
            ctypes.c_ulong(1),
            ctypes.c_ulong(0),
            ctypes.c_ulong(0),
            ctypes.c_ulong(0),
        ),
        "no_new_privs",
    )
    attr = _rights(abi)
    syscall = libc.syscall
    syscall.restype = ctypes.c_long
    ruleset = int(
        syscall(
            ctypes.c_long(_CREATE_RULESET),
            ctypes.byref(attr),
            ctypes.c_size_t(ctypes.sizeof(attr)),
            ctypes.c_uint32(0),
        )
    )
    _check(ruleset, "landlock_create_ruleset")
    try:
        _check(
            int(syscall(ctypes.c_long(_RESTRICT_SELF), ctypes.c_int(ruleset), ctypes.c_uint32(0))),
            "landlock_restrict_self",
        )
    finally:
        os.close(ruleset)
    return abi


def die_with_parent() -> None:
    """Have the kernel kill this process when its parent ends (Linux only)."""
    if not sys.platform.startswith("linux"):
        return
    libc = _libc()
    libc.prctl.restype = ctypes.c_int
    libc.prctl(
        ctypes.c_int(_PR_SET_PDEATHSIG),
        ctypes.c_ulong(signal.SIGKILL),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
        ctypes.c_ulong(0),
    )
