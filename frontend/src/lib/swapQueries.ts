import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { swapApi, type RunOverrides, type SwapPatch } from "./swapApi";
import type { SwapProject } from "../schemas";
import { useActiveJobs } from "./queries";

const ACTIVE = new Set(["queued", "running"]);
const hasActive = (p: SwapProject | undefined) => !!p && p.passes.some((x) => ACTIVE.has(x.status));

export function useSwaps() {
  return useQuery({
    queryKey: ["swaps"],
    queryFn: swapApi.list,
    refetchInterval: (q) => (q.state.data?.some(hasActive) ? 4000 : false),
  });
}

export function useSwap(id: string) {
  // The live queue also sees renders this page did not start (another tab, the API): whenever this project's jobs
  // change (one starts, one finishes) the project is fetched again, so a finished result shows without a reload.
  const qc = useQueryClient();
  const { data: jobs } = useActiveJobs();
  const mine = (jobs ?? []).filter((j) => j.swap_id === id).map((j) => `${j.job_id}:${j.status}`).join(",");
  useEffect(() => {
    void qc.invalidateQueries({ queryKey: ["swap", id] });
  }, [qc, id, mine]);
  return useQuery({
    queryKey: ["swap", id],
    queryFn: () => swapApi.get(id),
    // Fast while a render is queued or running, slow otherwise: a change made outside this page (the API, another tab) shows without a reload.
    refetchInterval: (q) => (hasActive(q.state.data) || mine ? 4000 : 15000),
    // Off app-wide; here it shows what changed outside the page (an assembly, a re-run from another tab) on coming back.
    // The scene cards keep their edits in local state, so a refetch never overwrites what is being typed.
    refetchOnWindowFocus: true,
  });
}

// The model, LoRAs and sampler of one swap pass, for the queue widget. Shares the project's cache entry with `useSwap`
// but adds no polling of its own (the page's `useSwap` keeps it fresh when open; otherwise a 15 s stale time applies).
export function useSwapPassParams(swapId: string | null | undefined, passId: string | null | undefined) {
  return useQuery({
    queryKey: ["swap", swapId],
    queryFn: () => swapApi.get(swapId as string),
    enabled: !!swapId && !!passId,
    staleTime: 15000,
    select: (p: SwapProject) => p.passes.find((x) => x.id === passId)?.params,
  });
}

export function useSwapCharacters() {
  return useQuery({ queryKey: ["swapCharacters"], queryFn: swapApi.characters });
}

function useSwapMutation<V>(id: string | null, fn: (v: V) => Promise<SwapProject | void>, ok?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      if (data && id) qc.setQueryData(["swap", id], data);
      qc.invalidateQueries({ queryKey: ["swaps"] });
      qc.invalidateQueries({ queryKey: ["activeJobs"] });
      if (ok) toast.success(ok);
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export const useCreateSwap = () =>
  useSwapMutation<{ title: string; file: File; removeOverlay?: boolean }>(null, (v) => swapApi.create(v.title, v.file, v.removeOverlay));
export const useReplaceSource = (id: string) =>
  useSwapMutation<{ use_final?: boolean; path?: string }>(id, (b) => swapApi.replaceSource(id, b), "Source replaced: scenes converted, passes planned again");
export const useApplySplit = (id: string) => useSwapMutation<number>(id, (i) => swapApi.applySplit(id, i), "Scene split: check each part with Preview masks");
export const useSetOverlay = (id: string) =>
  useSwapMutation<{ on: boolean; method?: "fast" | "redraw" }>(id, (v) => swapApi.setOverlay(id, v.on, v.method));
export const useCloneSwap = () =>
  useSwapMutation<{ id: string; title?: string }>(null, (v) => swapApi.clone(v.id, v.title), "Project cloned: same video, cuts, people and cast, no renders");
export const useDeleteSwap = () => useSwapMutation<string>(null, (id) => swapApi.remove(id));
export const useDetectScenes = (id: string) => useSwapMutation<void>(id, () => swapApi.detect(id), "Scenes detected");
export const usePatchSwap = (id: string) => useSwapMutation<SwapPatch>(id, (b) => swapApi.patch(id, b));
export const useSetCuts = (id: string) => useSwapMutation<number[]>(id, (c) => swapApi.setCuts(id, c), "Scenes updated");
export const useConfirmScenes = (id: string) => useSwapMutation<boolean>(id, (c) => swapApi.confirmScenes(id, c));
export const useMakeStills = (id: string) =>
  useSwapMutation<{ passId: string; prompt: string; count: number; seed?: number }>(
    id,
    (v) => swapApi.makeStills(id, v.passId, { prompt: v.prompt, count: v.count, seed: v.seed }),
    "Making stills",
  );
export const useDeleteStill = (id: string) => useSwapMutation<{ passId: string; stillId: string }>(id, (v) => swapApi.deleteStill(id, v.passId, v.stillId));
export const useViggleRun = (id: string) =>
  useSwapMutation<{ passId: string; stillId: string; size: number; seed?: number }>(
    id,
    (v) => swapApi.viggle(id, v.passId, { still_id: v.stillId, size: v.size, seed: v.seed }),
    "Queued with Viggle",
  );
export const useUpscalePass = (id: string) =>
  useSwapMutation<{ passId: string; processId: string; multiplier?: number }>(
    id,
    (v) => swapApi.upscale(id, v.passId, { process_id: v.processId, multiplier: v.multiplier }),
    "Queued",
  );
export const useMergeScenes = (id: string) => useSwapMutation<number>(id, (i) => swapApi.merge(id, i));
export const usePlanSwap = (id: string) => useSwapMutation<void>(id, () => swapApi.plan(id), "Plan built");
export const usePatchPass = (id: string) =>
  useSwapMutation<{ passId: string; prompt: string }>(id, (v) => swapApi.patchPass(id, v.passId, v.prompt), "Prompt saved");
export const useRunSwap = (id: string) =>
  useSwapMutation<{ quality: string; sceneIndex: number | null; overrides?: RunOverrides }>(
    id,
    (v) => swapApi.run(id, v.quality, v.sceneIndex, v.overrides),
    "Queued",
  );
export const useRerunPass = (id: string) =>
  useSwapMutation<{ passId: string; overrides?: RunOverrides }>(id, (v) => swapApi.rerun(id, v.passId, v.overrides), "Queued");
export const useCancelPass = (id: string) => useSwapMutation<string>(id, (p) => swapApi.cancel(id, p));
export const useAssembleSwap = (id: string) => useSwapMutation<void>(id, () => swapApi.assemble(id), "Video assembled");
export const useUseRun = (id: string) =>
  useSwapMutation<{ passId: string; runId: string }>(id, (v) => swapApi.useRun(id, v.passId, v.runId), "Now used in the final video");
export const useDeleteRun = (id: string) => useSwapMutation<{ passId: string; runId: string }>(id, (v) => swapApi.deleteRun(id, v.passId, v.runId), "Run deleted");
export const useMaskPreview = (id: string) =>
  useSwapMutation<number>(id, (i) => swapApi.maskPreview(id, i).then(() => swapApi.get(id)), "Masks checked");
export function useSwapSetup() {
  return useQuery({ queryKey: ["swapSetup"], queryFn: swapApi.setup, staleTime: 60_000 });
}
export const useTrimPass = (id: string) => useSwapMutation<{ passId: string; frames: number }>(id, (v) => swapApi.trim(id, v.passId, v.frames), "Trimmed");
