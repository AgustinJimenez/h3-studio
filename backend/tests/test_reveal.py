"""'Open folder' for assembled videos. Explorer is never started: Popen is replaced by a recorder.
Run: python -m backend.tests.test_reveal
"""
from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import reveal
from backend.swap import api, store


@contextmanager
def _recorder():
    calls: list = []
    real = reveal.subprocess.Popen
    reveal.subprocess.Popen = lambda cmd, *a, **k: calls.append(cmd)
    try:
        yield calls
    finally:
        reveal.subprocess.Popen = real


def _film(root: Path) -> Path:
    folder = root / "Imágenes nuevas"
    folder.mkdir()
    f = folder / "final video.mp4"
    f.write_bytes(b"x")
    return f


def test_selects_the_file_even_with_spaces_and_accents():
    with tempfile.TemporaryDirectory() as d, _recorder() as calls:
        f = _film(Path(d))
        reveal.show_in_folder(f.as_posix())  # forward slashes in, a Windows path out
        assert calls == [f'explorer /select,"{f.resolve()}"'], calls


def test_missing_or_empty_path_opens_nothing():
    with tempfile.TemporaryDirectory() as d, _recorder() as calls:
        for bad in (None, "", str(Path(d) / "gone.mp4"), d):
            try:
                reveal.show_in_folder(bad)
            except FileNotFoundError:
                continue
            raise AssertionError(f"no error for {bad!r}")
        assert calls == []


def test_swap_route():
    with tempfile.TemporaryDirectory() as d, _recorder() as calls:
        root = Path(d)
        store.ROOT = root / "swaps"
        app = FastAPI()
        app.include_router(api.router)
        tc = TestClient(app)
        assert tc.post("/swaps/nope/open-folder").status_code == 404
        project = {"id": "p1", "final": {"path": None, "status": None}}
        real = api._get
        api._get = lambda pid: project
        try:
            r = tc.post("/swaps/p1/open-folder")
            assert r.status_code == 404 and r.json()["detail"] == "no assembled video yet", r.text
            project["final"] = {"path": str(root / "gone.mp4"), "status": "done"}
            assert tc.post("/swaps/p1/open-folder").status_code == 404
            assert calls == []
            f = _film(root)
            project["final"] = {"path": str(f), "status": "done"}
            r = tc.post("/swaps/p1/open-folder")
            assert r.status_code == 200 and r.json() == {"ok": True}, r.text
            assert calls == [f'explorer /select,"{f.resolve()}"'], calls
        finally:
            api._get = real


if __name__ == "__main__":
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok    {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}: {type(exc).__name__}: {exc}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
