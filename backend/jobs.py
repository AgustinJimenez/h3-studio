"""Generation job tracking, ported from shared/mcp_server.py's _JobRecord /
_JobStore pattern, extended into a real FIFO queue: WanGPSession only runs
one job at a time, so instead of rejecting a second submit() with a 409,
JobStore accepts it immediately (status -> "queued") and starts it the
moment the previous job finishes (status -> "running"). Generic over what's
being generated (a clip, a character's reference video, ...) — the caller
supplies the destination path and what to do with the result."""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Callable


CANCELLED = "Cancelled by user"
BUSY_MESSAGE = "already has a generation in progress"  # WanGP session still holding the previous job
RETRY_SECONDS = 1.0


class _JobRecord:
    def __init__(self, job_id: str, job: Any, dest_path: Path, on_done: Callable[..., None]) -> None:
        self.job_id = job_id
        self.job = job
        self.dest_path = dest_path
        self.on_done = on_done
        self.created_at = time.time()
        self._watcher = threading.Thread(target=self._watch, daemon=True, name=f"job-{job_id}")

    def start(self) -> None:
        self._watcher.start()

    def is_done(self) -> bool:
        return self.job.done

    def _watch(self) -> None:
        for _ in self.job.events.iter(timeout=0.2):
            pass  # events are ignored for now; only the final result matters
        self._finalize()

    def _finalize(self) -> None:
        duration_seconds = round(time.time() - self.created_at, 1)
        try:
            result = self.job.result(timeout=0)
        except Exception as exc:  # pragma: no cover - defensive
            self.on_done(status="failed", output_path=None, error=str(exc), duration_seconds=duration_seconds)
            return

        if result.success and result.generated_files:
            # WanGP always writes into the session-wide staging output_dir;
            # move the finished file into its real destination.
            src_path = Path(result.generated_files[0])
            # A suffix-less dest_path means "keep whatever format WanGP wrote"
            # (image jobs: the extension follows server_config's image codec).
            if not self.dest_path.suffix:
                self.dest_path = self.dest_path.with_suffix(src_path.suffix)
            self.dest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src_path), str(self.dest_path))
            self.on_done(status="done", output_path=str(self.dest_path), error=None, duration_seconds=duration_seconds)
        else:
            message = "; ".join(error.message for error in result.errors) or "generation failed"
            self.on_done(status="failed", output_path=None, error=message, duration_seconds=duration_seconds)


class _CallableRecord:
    """A queued job that isn't a WanGP task (e.g. a ComfyUI generation):
    runner(dest_path) does the work on a background thread and returns the
    produced file's path. Shares the JobStore's single slot with WanGP jobs so
    two generations never fight over the GPU."""

    def __init__(self, job_id: str, runner: Callable[[Path], Path], dest_path: Path, on_done: Callable[..., None],
                 on_cancel: Callable[[], None] | None = None) -> None:
        self.job_id = job_id
        self.on_cancel = on_cancel
        self.runner = runner
        self.dest_path = dest_path
        self.on_done = on_done
        self.created_at = time.time()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"job-{job_id}")

    def start(self) -> None:
        self._thread.start()

    def is_done(self) -> bool:
        return self._done.is_set()

    def _run(self) -> None:
        try:
            output = Path(self.runner(self.dest_path))
        except Exception as exc:
            self._done.set()
            self.on_done(status="failed", output_path=None, error=str(exc), duration_seconds=round(time.time() - self.created_at, 1))
            return
        self._done.set()
        self.on_done(status="done", output_path=str(output), error=None, duration_seconds=round(time.time() - self.created_at, 1))


class _PendingItem:
    def __init__(self, job_id: str, settings: dict[str, Any] | None, dest_path: Path, on_done: Callable[..., None], on_running: Callable[[], None] | None,
                 runner: Callable[[Path], Path] | None = None, on_cancel: Callable[[], None] | None = None) -> None:
        self.job_id = job_id
        self.on_cancel = on_cancel
        self.settings = settings
        self.runner = runner
        self.dest_path = dest_path
        self.on_done = on_done
        self.on_running = on_running


class JobStore:
    """A FIFO queue in front of the one WanGPSession job slot. submit() always
    accepts and returns a job_id right away; the item runs immediately if the
    session is idle, otherwise it waits in line and starts automatically as
    soon as the current job's watcher thread calls _finalize()."""

    def __init__(self, session: Any) -> None:
        self._session = session
        self._jobs: dict[str, _JobRecord | _CallableRecord] = {}
        self._active_job_id: str | None = None
        self._pending: deque[_PendingItem] = deque()
        self._lock = threading.RLock()

    def is_busy(self) -> bool:
        # The slot stays taken until the finished job's on_done has run (see _on_item_done): a record is marked done just
        # before that, and treating it as free let a submit() in that gap start a second job alongside the next one.
        with self._lock:
            return self._active_job_id is not None

    def queue_length(self) -> int:
        with self._lock:
            return len(self._pending)

    def submit(
        self,
        settings: dict[str, Any],
        dest_path: Any,
        on_done: Callable[..., None],
        on_queued: Callable[[str], None] | None = None,
        on_running: Callable[[], None] | None = None,
    ) -> str:
        """Always accepts. on_queued(job_id) runs synchronously before this
        call returns, so the caller can record the job_id/status='queued'
        without racing a job that starts (or even finishes) immediately.
        on_running() fires right before the item is actually handed to
        WanGP (status -> 'running'). on_done(status=..., output_path=...,
        error=...) fires from a background thread once it finishes."""
        job_id = uuid.uuid4().hex
        item = _PendingItem(job_id, settings, dest_path, on_done, on_running)
        with self._lock:
            self._pending.append(item)
            if on_queued is not None:
                on_queued(job_id)
            self._maybe_start_next()
        return job_id

    def submit_callable(
        self,
        runner: Callable[[Path], Path],
        dest_path: Any,
        on_done: Callable[..., None],
        on_queued: Callable[[str], None] | None = None,
        on_running: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> str:
        """Like submit(), for work done outside WanGP: runner(dest_path) runs
        in the same FIFO slot and returns the produced file's path. on_cancel
        (optional) is what to call to stop it while it is running."""
        job_id = uuid.uuid4().hex
        item = _PendingItem(job_id, None, dest_path, on_done, on_running, runner=runner, on_cancel=on_cancel)
        with self._lock:
            self._pending.append(item)
            if on_queued is not None:
                on_queued(job_id)
            self._maybe_start_next()
        return job_id

    def _maybe_start_next(self) -> None:
        """Caller must hold self._lock."""
        if self.is_busy() or not self._pending:
            return
        item = self._pending.popleft()
        if item.runner is not None:
            record: _JobRecord | _CallableRecord = _CallableRecord(item.job_id, item.runner, item.dest_path, self._on_item_done(item), item.on_cancel)
        else:
            try:
                job = self._session.submit_task(item.settings)
            except Exception as exc:  # noqa: BLE001
                if BUSY_MESSAGE in str(exc):
                    # The previous generation has not been released by WanGP yet (this runs from its completion
                    # callback): keep the item first in line and try again shortly instead of losing it.
                    self._pending.appendleft(item)
                    timer = threading.Timer(RETRY_SECONDS, self._retry_start)
                    timer.daemon = True
                    timer.start()
                    return
                # Anything else fails this item only; the rest of the queue goes on.
                threading.Thread(target=item.on_done, kwargs=dict(status="failed", output_path=None, error=str(exc), duration_seconds=0),
                                 daemon=True).start()
                self._maybe_start_next()
                return
            record = _JobRecord(item.job_id, job, item.dest_path, self._on_item_done(item))
        self._jobs[item.job_id] = record
        self._active_job_id = item.job_id
        if item.on_running is not None:
            item.on_running()
        record.start()

    def _retry_start(self) -> None:
        with self._lock:
            self._maybe_start_next()

    def _on_item_done(self, item: _PendingItem) -> Callable[..., None]:
        def _wrapped(**kwargs: Any) -> None:
            try:
                item.on_done(**kwargs)
            finally:
                with self._lock:
                    if self._active_job_id == item.job_id:
                        self._active_job_id = None
                    self._maybe_start_next()

        return _wrapped

    def cancel(self, job_id: str) -> bool:
        """Stops a queued job (removed from the line, reported as failed/CANCELLED) or asks the running one to
        stop. Returns False when the job is unknown, already finished, or cannot be stopped while running."""
        with self._lock:
            for item in list(self._pending):
                if item.job_id == job_id:
                    self._pending.remove(item)
                    pending = item
                    break
            else:
                pending = None
            record = self._jobs.get(job_id) if pending is None else None
            running = record is not None and job_id == self._active_job_id and not record.is_done()
        if pending is not None:
            pending.on_done(status="failed", output_path=None, error=CANCELLED, duration_seconds=0)
            return True
        if not running:
            return False
        if isinstance(record, _JobRecord):
            record.job.cancel()
            return True
        if record.on_cancel is None:
            return False
        record.on_cancel()
        return True

    def next_is_callable(self) -> bool:
        """True when the next job in line is a callable one (all of them run on ComfyUI), so a ComfyUI runner can
        leave its models loaded for it instead of unloading and reloading them between back-to-back jobs."""
        with self._lock:
            return bool(self._pending) and self._pending[0].runner is not None

    def snapshot(self) -> list[dict[str, Any]]:
        """Live queue in execution order: the running job (if any) first,
        then pending ones. Used by /jobs/active to tell real jobs apart from
        stale 'queued'/'running' statuses left in the store by a restart."""
        with self._lock:
            out: list[dict[str, Any]] = []
            if self.is_busy():
                record = self._jobs[self._active_job_id]
                out.append({"job_id": record.job_id, "status": "running", "started_at": record.created_at})
            out.extend({"job_id": item.job_id, "status": "queued", "started_at": None} for item in self._pending)
            return out

    def get(self, job_id: str) -> _JobRecord | _CallableRecord | None:
        with self._lock:
            return self._jobs.get(job_id)
