"""Locking a process down before it reads untrusted input (Security AV-1).

``restrict()`` stops the calling process from ever gaining privileges
(``PR_SET_NO_NEW_PRIVS``) and puts it in a Landlock domain without a single
rule. From then on it can open no file or directory, list none, create or
remove nothing and start no program, whatever the file modes say: secrets,
configuration and media are out of reach. With Landlock ABI 4 (Linux 6.7)
it can also neither bind nor connect a TCP socket; ABI 6 (Linux 6.12) also
keeps it from signalling processes outside the domain and from abstract
UNIX sockets.

Landlock does not cover UDP or pathname UNIX sockets, nor TCP before ABI 4,
so ``restrict()`` then adds a seccomp filter (Security AV-5, AV-6): the
system calls that create sockets (``socket``, ``socketpair``), io_uring
rings (which could open sockets without them) and processes or threads
(``clone``, ``clone3``, ``fork``, ``vfork``) fail with ``EPERM``, on every
kernel. A system call of another architecture (32-bit calls on a 64-bit
kernel, x32 on x86_64) kills the process. The process then reaches no
network, not even DNS, and starts nothing that could outlive it. File
descriptors it already holds, such as standard input and output, keep
working. Neither lock can be lifted.

Landlock and seccomp need no privileges, only a kernel that has Landlock
enabled (Linux 5.13 or newer with ``landlock`` in the boot's LSM list) and
an amd64 or arm64 machine. Container runtimes allow their system calls
(Docker since 20.10.18). Where either is missing, ``SandboxUnavailableError``:
callers refuse the work instead of doing it unlocked.

Only the standard library is imported here, so a locked-down child process
can import this module without loading anything else of FRAMEHALL.
"""

from __future__ import annotations

import ctypes
import errno
import os
import signal
import sys
from typing import Final, NamedTuple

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
# The oldest ABI accepted: files are what matters most (secrets on disk), and
# the seccomp filter closes the network on every ABI.
MIN_ABI: Final = 1

# seccomp: seccomp(SECCOMP_SET_MODE_FILTER, SECCOMP_FILTER_FLAG_TSYNC, prog).
_SECCOMP_SET_MODE_FILTER: Final = 1
_SECCOMP_FILTER_FLAG_TSYNC: Final = 1 << 0
# Classic BPF over struct seccomp_data: nr at offset 0, arch at offset 4.
_LD_W_ABS: Final = 0x20
_JEQ_K: Final = 0x15
_JGE_K: Final = 0x35
_RET_K: Final = 0x06
_NR_OFFSET: Final = 0
_ARCH_OFFSET: Final = 4
_RET_KILL_PROCESS: Final = 0x8000_0000
_RET_ERRNO: Final = 0x0005_0000
_RET_ALLOW: Final = 0x7FFF_0000
_X32_SYSCALL_BIT: Final = 0x4000_0000


class _Arch(NamedTuple):
    audit: int  # AUDIT_ARCH_* of the native system calls
    seccomp: int  # number of seccomp(2)
    refused: tuple[int, ...]  # answered with EPERM
    x32: bool = False


# The numbers come from the kernel's system call tables (asm/unistd_64.h for
# x86_64, the generic table for arm64, which has no fork or vfork).
_ARCHES: Final = {
    "x86_64": _Arch(
        audit=0xC000_003E,
        seccomp=317,
        # socket, socketpair, io_uring_setup, clone, fork, vfork, clone3
        refused=(41, 53, 425, 56, 57, 58, 435),
        x32=True,
    ),
    "aarch64": _Arch(
        audit=0xC000_00B7,
        seccomp=277,
        # socket, socketpair, io_uring_setup, clone, clone3
        refused=(198, 199, 425, 220, 435),
    ),
}


class SandboxUnavailableError(RuntimeError):
    """This machine cannot lock the process down (no Landlock, no filter)."""


class _RulesetAttr(ctypes.Structure):
    _fields_ = (
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    )


class _SockFilter(ctypes.Structure):
    _fields_ = (
        ("code", ctypes.c_uint16),
        ("jt", ctypes.c_uint8),
        ("jf", ctypes.c_uint8),
        ("k", ctypes.c_uint32),
    )


class _SockFprog(ctypes.Structure):
    _fields_ = (("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter)))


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

    Raises ``SandboxUnavailableError`` when the kernel has no Landlock or the
    machine is neither amd64 nor arm64 (the process is then unchanged), or
    when a step fails (the process is then partly locked down and must not
    go on). Landlock binds only the calling thread: call it while the
    process has no other thread.
    """
    abi = landlock_abi()
    if abi < MIN_ABI:
        msg = "Landlock is not available"
        raise SandboxUnavailableError(msg)
    arch = _ARCHES.get(os.uname().machine)
    if arch is None:
        msg = f"no system call filter for {os.uname().machine}"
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
    _refuse_system_calls(libc, arch)
    return abi


def _filter(arch: _Arch) -> list[tuple[int, int, int, int]]:
    """The seccomp program: (code, jump if true, jump if false, k) each."""
    program = [
        (_LD_W_ABS, 0, 0, _ARCH_OFFSET),
        (_JEQ_K, 1, 0, arch.audit),
        (_RET_K, 0, 0, _RET_KILL_PROCESS),
        (_LD_W_ABS, 0, 0, _NR_OFFSET),
    ]
    if arch.x32:
        program += [(_JGE_K, 0, 1, _X32_SYSCALL_BIT), (_RET_K, 0, 0, _RET_KILL_PROCESS)]
    for number in arch.refused:
        program += [(_JEQ_K, 0, 1, number), (_RET_K, 0, 0, _RET_ERRNO | errno.EPERM)]
    program.append((_RET_K, 0, 0, _RET_ALLOW))
    return program


def _refuse_system_calls(libc: ctypes.CDLL, arch: _Arch) -> None:
    syscall = libc.syscall
    syscall.restype = ctypes.c_long
    program = _filter(arch)
    instructions = (_SockFilter * len(program))(*(_SockFilter(*step) for step in program))
    prog = _SockFprog(len(program), instructions)
    # TSYNC: every thread of the process gets the filter, or none does
    # (the call then answers with the thread that could not take it).
    result = int(
        syscall(
            ctypes.c_long(arch.seccomp),
            ctypes.c_uint(_SECCOMP_SET_MODE_FILTER),
            ctypes.c_uint(_SECCOMP_FILTER_FLAG_TSYNC),
            ctypes.byref(prog),
        )
    )
    _check(result, "seccomp")
    if result != 0:
        msg = f"seccomp: thread {result} could not take the filter"
        raise SandboxUnavailableError(msg)


def available() -> bool:
    """Whether ``restrict()`` can lock a process down on this machine."""
    return landlock_abi() >= MIN_ABI and os.uname().machine in _ARCHES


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
