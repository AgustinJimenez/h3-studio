from __future__ import annotations

import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from backend import jobs


class _Events:
    def iter(self, timeout: float = 0.2):
        return iter(())


class _Job:
    """A WanGP job that is already finished and wrote `out`."""

    def __init__(self, out: Path) -> None:
        self.done = True
        self.events = _Events()
        self._out = out

    def result(self, timeout: float = 0):
        return SimpleNamespace(success=True, generated_files=[str(self._out)], errors=[])


class _Session:
    """Refuses the first `busy` submits the way WanGP does while it still holds the previous job."""

    def __init__(self, folder: Path, busy: int = 0, broken: set[str] | None = None) -> None:
        self.folder, self.busy, self.broken, self.calls = folder, busy, broken or set(), []

    def submit_task(self, settings: dict):
        self.calls.append(settings["name"])
        if settings["name"] in self.broken:
            raise ValueError("bad settings")
        if self.busy:
            self.busy -= 1
            raise RuntimeError("WanGP session already has a generation in progress")
        out = self.folder / f"{settings['name']}_staged.mp4"
        out.write_bytes(b"x")
        return _Job(out)


def _wait(done: dict, keys: set[str]) -> None:
    for _ in range(200):
        if keys <= done.keys():
            return
        threading.Event().wait(0.05)
    raise AssertionError(f"not finished: {keys - done.keys()}")


def test_a_busy_session_keeps_the_job_and_retries_it():
    jobs.RETRY_SECONDS = 0.05
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        session = _Session(d, busy=2)
        store = jobs.JobStore(session=session)
        done: dict[str, dict] = {}
        store.submit({"name": "a"}, d / "a.mp4", lambda **kw: done.__setitem__("a", kw))
        _wait(done, {"a"})
        assert done["a"]["status"] == "done" and session.calls == ["a", "a", "a"]


def test_a_job_that_cannot_be_submitted_fails_alone_and_the_queue_goes_on():
    jobs.RETRY_SECONDS = 0.05
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        session = _Session(d, broken={"a"})
        store = jobs.JobStore(session=session)
        done: dict[str, dict] = {}
        gate = threading.Event()
        # Hold the slot with a non-WanGP job so "a" and "b" both wait in line.
        store.submit_callable(lambda dest: (gate.wait(5), dest.write_bytes(b"x"), dest)[2], d / "first.mp4", lambda **kw: done.__setitem__("first", kw))
        store.submit({"name": "a"}, d / "a.mp4", lambda **kw: done.__setitem__("a", kw))
        store.submit({"name": "b"}, d / "b.mp4", lambda **kw: done.__setitem__("b", kw))
        gate.set()
        _wait(done, {"first", "a", "b"})
        assert done["a"]["status"] == "failed" and "bad settings" in done["a"]["error"]
        assert done["b"]["status"] == "done"


def test_a_job_submitted_while_the_previous_on_done_runs_waits_for_it():
    with tempfile.TemporaryDirectory() as t:
        d = Path(t)
        store = jobs.JobStore(session=None)
        in_on_done, release, done = threading.Event(), threading.Event(), {}

        def slow_on_done(**kw):
            in_on_done.set()
            release.wait(5)
            done["a"] = kw

        store.submit_callable(lambda dest: (dest.write_bytes(b"x"), dest)[1], d / "a.mp4", slow_on_done)
        assert in_on_done.wait(5)
        store.submit_callable(lambda dest: (dest.write_bytes(b"x"), dest)[1], d / "b.mp4", lambda **kw: done.__setitem__("b", kw))
        assert [e["status"] for e in store.snapshot()][-1] == "queued"  # not started next to the finishing job
        release.set()
        _wait(done, {"a", "b"})
        assert done["b"]["status"] == "done"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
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
