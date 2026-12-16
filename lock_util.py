import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

LOCK_FILE = Path("scratch") / "word_com.lock"
_THREAD_LOCK = threading.Lock()


@contextmanager
def word_com_lock(
    lock_path: Path = LOCK_FILE,
    timeout: float = 60.0,
    poll_interval: float = 0.25,
    stale_after: float = 180.0,
) -> Iterator[None]:
    """Acquire both an in-process thread lock and an atomic file-based mutex."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout

    with _THREAD_LOCK:
        fd = None
        while True:
            try:
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                os.write(fd, f"{os.getpid()}\n{time.time()}".encode("utf-8"))
                break
            except FileExistsError:
                # Clear lock file if it was left behind by a crashed process
                try:
                    age = time.time() - lock_path.stat().st_mtime
                    if age > stale_after:
                        lock_path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue

                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out waiting for Word COM lock: {lock_path}"
                    )
                time.sleep(poll_interval)

        try:
            yield
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            lock_path.unlink(missing_ok=True)