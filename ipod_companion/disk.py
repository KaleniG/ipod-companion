"""Writing to the iPod so that a pulled cable is noticed the next time.

What was being written can then be damaged: files whose place on the disk was never
noted down. Even deleting such a file makes Linux stop all writing, and new files could
get the same place as old ones. So before anything is written, an empty file says so on
the disk. If it is still there when the iPod is connected, the file system is repaired
before the app writes again.
"""
import contextlib
import ctypes
import os
import re
import threading

FOLDER = ".ipod-companion"
MARK = FOLDER + "/writing"
PART = ".rockbox/ipod-companion.part"  # the song being copied

_lock = threading.Lock()
_writers = {}       # mount -> how many are writing


def _sync(disk):
    """Whether everything is on the disk now."""
    return ctypes.CDLL(None).syncfs(disk) == 0


def _mount(disk):
    """Tells an iPod from the same one connected again at the same place."""
    with open(f"/proc/self/fdinfo/{disk}", encoding="ascii") as f:
        return int(re.search(r"^mnt_id:\s*(\d+)", f.read(), re.M)[1])


@contextlib.contextmanager
def open_disk(root):
    """A handle that keeps meaning this disk, even if another one is connected at the same place."""
    disk = os.open(root, os.O_RDONLY)
    try:
        yield disk
    finally:
        os.close(disk)


@contextlib.contextmanager
def writing(root):
    """Around everything that writes to the iPod."""
    with open_disk(root) as disk:
        mount = _mount(disk)
        with _lock:
            if not _writers.get(mount):
                with contextlib.suppress(FileExistsError):
                    os.mkdir(FOLDER, dir_fd=disk)
                os.close(os.open(MARK, os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=disk))
                _sync(disk)
            _writers[mount] = _writers.get(mount, 0) + 1
        try:
            yield
        finally:
            with _lock:
                _writers[mount] -= 1
                if not _writers[mount]:
                    del _writers[mount]
                    if _sync(disk):
                        with contextlib.suppress(OSError):
                            os.unlink(MARK, dir_fd=disk)
                            _sync(disk)


def interrupted(root):
    """Whether the iPod was pulled out while it was written to."""
    try:
        with open_disk(root) as disk, _lock:
            return _mount(disk) not in _writers and any(os.path.exists(os.path.join(root, f)) for f in (MARK, PART))
    except OSError:
        return False


def repaired(root):
    """The file system was repaired, so what the interrupted writing left can go."""
    for name in (PART, MARK):
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(root, name))
