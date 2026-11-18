"""Serialize memory-intensive exports and reclaim interrupted jobs on the next run."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .catalog import ContractError


@contextmanager
def assembly_workspace(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ContractError("Сервер формирует другой договор", 503, code="assembly_busy") from None
        for abandoned in root.glob("assembly-*"):
            shutil.rmtree(abandoned)
        with TemporaryDirectory(dir=root, prefix="assembly-") as directory:
            yield Path(directory)
    finally:
        os.close(directory_fd)
