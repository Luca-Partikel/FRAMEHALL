"""The child process that renders one profile picture (Security AV-1).

Core runs ``python -I -B -m framehall.profiles.render`` for every upload
(``framehall.profiles.avatars``), without environment variables or open
files other than its pipes: the upload arrives on standard input, the
stored JPEG leaves on standard output, and the exit status says what went
wrong (``EXIT_*``). Before it reads a byte of the upload, the process caps
its memory and CPU time, gives up starting processes, loads every image
module it may need and locks itself down (``framehall.sandbox``): a decoder
bug then reaches no file, starts no program, opens no socket and leaves
nothing behind that outlives the child.

Only the standard library, Pillow and the two modules above are imported.
"""

from __future__ import annotations

import resource
import sys
from typing import Final

from framehall import sandbox
from framehall.profiles import picture

EXIT_OK: Final = 0
EXIT_UNSUPPORTED: Final = 10
EXIT_BROKEN: Final = 11
EXIT_TOO_LARGE: Final = 12
EXIT_NO_SANDBOX: Final = 13
# Address space: Python with Pillow loaded uses about 60 MiB; the largest
# allowed image needs about 240 MiB more (picture.MAX_PIXELS).
MEMORY_LIMIT_BYTES: Final = 768 * 1024 * 1024
# CPU seconds: SIGXCPU at the soft limit, SIGKILL one second later.
CPU_LIMIT_SECONDS: Final = 10


def _limit() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_SECONDS, CPU_LIMIT_SECONDS + 1))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    # No new process or thread (Security AV-6): the user already has some, so
    # fork and clone fail with EAGAIN. Root and CAP_SYS_RESOURCE ignore it;
    # the seccomp filter of sandbox.restrict() refuses them for everyone.
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def main() -> int:
    sandbox.die_with_parent()
    _limit()
    picture.prepare()
    try:
        sandbox.restrict()
    except sandbox.SandboxUnavailableError:
        return EXIT_NO_SANDBOX
    data = sys.stdin.buffer.read(picture.MAX_AVATAR_UPLOAD_BYTES + 1)
    if len(data) > picture.MAX_AVATAR_UPLOAD_BYTES:
        return EXIT_TOO_LARGE
    try:
        rendered = picture.render(data)
    except picture.UnsupportedImageError:
        return EXIT_UNSUPPORTED
    except (picture.ImageTooLargeError, MemoryError):
        return EXIT_TOO_LARGE
    except Exception:
        return EXIT_BROKEN
    sys.stdout.buffer.write(rendered)
    sys.stdout.buffer.flush()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
