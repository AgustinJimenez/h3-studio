import { useEffect, useState } from "react";
import StatusBadge from "./StatusBadge";
import { useActiveJobs } from "../lib/queries";
import type { SwapPass } from "../schemas";

function clock(startedAt: number | null | undefined, now: number) {
  if (!startedAt) return null;
  const s = Math.max(0, Math.round(now / 1000 - startedAt));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// One line at the top of a scene card: where this scene's render is (queued at position N, running with its stage and
// step, done, failed), from the same live queue the floating queue list shows. A LoRA-method scene can have several
// passes; the one in progress (else the latest state) is shown.
export default function SwapSceneStatus({ passes }: { passes: SwapPass[] }) {
  const { data: jobs } = useActiveJobs();
  const [now, setNow] = useState(Date.now());
  const running = passes.find((p) => p.status === "running");
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [running]);
  if (!passes.length) return null;

  if (running) {
    const job = jobs?.find((j) => j.target_id === running.id);
    const p = job?.progress;
    const pct = p?.fraction != null ? Math.round(p.fraction * 100) : null;
    return (
      <span className="flex w-full flex-col gap-0.5" title={job?.label}>
        <span className="flex items-center gap-1.5 text-xs">
          <StatusBadge status="running" />
          <span className="text-text-h">{p?.stage ?? "Starting"}</span>
          {p?.value != null && p?.max ? (
            <span className="text-text-muted">
              · step {p.value}/{p.max} ({pct}%)
            </span>
          ) : null}
          <span className="text-text-muted">· {clock(running.started_at ?? job?.started_at, now) ?? "0:00"}</span>
        </span>
        <span className="h-1.5 w-full overflow-hidden rounded bg-bg">
          <span
            className={`block h-full rounded bg-accent ${pct == null ? "w-1/3 animate-pulse" : "transition-all"}`}
            style={pct == null ? undefined : { width: `${pct}%` }}
          />
        </span>
      </span>
    );
  }
  const queued = passes.filter((p) => p.status === "queued");
  if (queued.length) {
    const positions = queued
      .map((p) => jobs?.find((j) => j.target_id === p.id)?.position)
      .filter((x): x is number => x != null);
    return (
      <span className="flex items-center gap-1.5 text-xs">
        <StatusBadge status="queued" />
        <span className="text-text-muted">{positions.length ? `position ${Math.min(...positions)} in the queue` : "waiting"}</span>
      </span>
    );
  }
  const failed = passes.find((p) => p.status === "failed");
  if (failed) {
    return (
      <span className="flex items-center gap-1.5 text-xs" title={failed.error ?? undefined}>
        <StatusBadge status="failed" />
      </span>
    );
  }
  const done = passes.filter((p) => p.status === "done");
  if (done.length && done.length === passes.length) {
    const secs = done.reduce((a, p) => a + (p.seconds ?? 0), 0);
    return (
      <span className="flex items-center gap-1.5 text-xs">
        <StatusBadge status="done" />
        {secs ? <span className="text-text-muted">took {Math.round(secs / 60)} min</span> : null}
      </span>
    );
  }
  return null;
}
