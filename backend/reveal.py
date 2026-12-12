"""Open File Explorer, on the PC running the backend, with one file selected."""
from __future__ import annotations

import subprocess
from pathlib import Path


def show_in_folder(path: str | None) -> None:
    if not path or not Path(path).is_file():
        raise FileNotFoundError(path or "no path")
    # One command string: Explorer misparses the quoting of an argument list. Its exit code is 1 even on success, so it is not checked.
    subprocess.Popen(f'explorer /select,"{Path(path).resolve()}"')
