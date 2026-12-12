import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { remakeApi, type RemakeProject } from "./remakeApi";
import { useActiveJobs } from "./queries";

const ACTIVE = new Set(["queued", "running"]);
const hasActive = (p: RemakeProject | undefined) => !!p && (p.frames.some((f) => ACTIVE.has(f.status)) || p.clips.some((c) => ACTIVE.has(c.status)));

export function useRemakes() {
  return useQuery({ queryKey: ["remakes"], queryFn: remakeApi.list, refetchInterval: (q) => (q.state.data?.some(hasActive) ? 4000 : false) });
}

export function useRemake(id: string) {
  const qc = useQueryClient();
  const { data: jobs } = useActiveJobs();
  const mine = (jobs ?? []).filter((j) => j.remake_id === id).map((j) => `${j.job_id}:${j.status}`).join(",");
  useEffect(() => {
    void qc.invalidateQueries({ queryKey: ["remake", id] });
  }, [qc, id, mine]);
  return useQuery({
    queryKey: ["remake", id],
    queryFn: () => remakeApi.get(id),
    refetchInterval: (q) => (hasActive(q.state.data) || mine ? 3000 : 15000),
    refetchOnWindowFocus: true,
  });
}

// Every mutation of a project answers with the whole project: it goes straight into the cache.
export function useRemakeAction<A>(id: string, fn: (arg: A) => Promise<RemakeProject>, success?: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (project) => {
      qc.setQueryData(["remake", id], project);
      void qc.invalidateQueries({ queryKey: ["remakes"] });
      void qc.invalidateQueries({ queryKey: ["activeJobs"] });
      if (success) toast.success(success);
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useCreateRemake() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ title, file }: { title: string; file: File }) => remakeApi.create(title, file),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["remakes"] }),
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useDeleteRemake() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: remakeApi.remove,
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["remakes"] }),
    onError: (e: Error) => toast.error(e.message),
  });
}
