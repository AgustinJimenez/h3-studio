import { API_BASE } from "./api";

export type RemakeTake = { id: string; path: string; url: string | null; seed: number; created_at: number };
export type RemakePerson = {
  id?: string;
  label: string;
  box: number[] | null; // x1, y1, x2, y2 in the frame image's pixels
  text: string; // SAM text, used when there is no box
  select: string;
  index: number;
  cast_id: string | null;
  ref_ids: string[];
  prompt: string;
};
export type RemakeFrame = {
  id: string;
  frame: number;
  width: number;
  height: number;
  image_url: string | null;
  mask_url: string | null;
  prompt: string;
  ref_ids: string[];
  people: RemakePerson[];
  takes: RemakeTake[];
  chosen: string | null;
  status: string;
  error: string | null;
};
export type RemakeRun = { id: string; url: string | null; seconds: number; width: number; height: number; frames: number; created_at: number };
export type RemakeClip = {
  id: string;
  start: number;
  end: number;
  pins: string[];
  action: string;
  seed: number | null;
  status: string;
  error: string | null;
  output_url: string | null;
  length: number;
  problems: string[];
  runs: RemakeRun[];
};
export type RemakeRef = { id: string; path: string; url: string | null; name: string };
export type RemakeCast = { id: string; name: string; description: string; image_path: string | null; url: string | null };
export type RemakeProject = {
  id: string;
  title: string;
  settings: { quality: string; seed: number; source_description: string };
  source: { preview_url: string | null; width: number; height: number; fps: number; frames: number; has_audio: boolean; work_size: number[] };
  cast: RemakeCast[];
  refs: RemakeRef[];
  frames: RemakeFrame[];
  clips: RemakeClip[];
  final: { url: string | null; status: string; error: string | null };
  max_pins: number;
};

async function call<T>(path: string, options?: RequestInit): Promise<T> {
  const isForm = options?.body instanceof FormData;
  const res = await fetch(`${API_BASE}${path}`, { headers: isForm || !options?.body ? undefined : { "Content-Type": "application/json" }, ...options });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : detail;
    } catch {
      // keep statusText
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

const json = (method: string, body?: unknown): RequestInit => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export type FramePatch = Partial<Pick<RemakeFrame, "prompt" | "ref_ids" | "people">> & { chosen?: string };
export type ClipBody = { start: number; end: number; pins: string[]; action?: string; seed?: number | null };

export const remakeApi = {
  list: () => call<RemakeProject[]>("/remakes"),
  get: (id: string) => call<RemakeProject>(`/remakes/${id}`),
  create: (title: string, file: File) => {
    const form = new FormData();
    form.append("title", title);
    form.append("file", file);
    return call<RemakeProject>("/remakes", { method: "POST", body: form });
  },
  remove: (id: string) => call<{ ok: boolean }>(`/remakes/${id}`, json("DELETE")),
  patch: (id: string, body: { title?: string; quality?: string; seed?: number; source_description?: string; cast?: Partial<RemakeCast>[] }) =>
    call<RemakeProject>(`/remakes/${id}`, json("PATCH", body)),
  addRef: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return call<RemakeProject>(`/remakes/${id}/refs`, { method: "POST", body: form });
  },
  deleteRef: (id: string, refId: string) => call<RemakeProject>(`/remakes/${id}/refs/${refId}`, json("DELETE")),
  addFrame: (id: string, frame: number) => call<RemakeProject>(`/remakes/${id}/frames`, json("POST", { frame })),
  patchFrame: (id: string, frameId: string, body: FramePatch) => call<RemakeProject>(`/remakes/${id}/frames/${frameId}`, json("PATCH", body)),
  deleteFrame: (id: string, frameId: string) => call<RemakeProject>(`/remakes/${id}/frames/${frameId}`, json("DELETE")),
  editFrame: (id: string, frameId: string, count: number) => call<RemakeProject>(`/remakes/${id}/frames/${frameId}/edit`, json("POST", { count })),
  previewMasks: (id: string, frameId: string) => call<RemakeProject>(`/remakes/${id}/frames/${frameId}/masks`, json("POST")),
  addClip: (id: string, body: ClipBody) => call<RemakeProject>(`/remakes/${id}/clips`, json("POST", body)),
  patchClip: (id: string, clipId: string, body: Partial<ClipBody>) => call<RemakeProject>(`/remakes/${id}/clips/${clipId}`, json("PATCH", body)),
  deleteClip: (id: string, clipId: string) => call<RemakeProject>(`/remakes/${id}/clips/${clipId}`, json("DELETE")),
  generateClip: (id: string, clipId: string) => call<RemakeProject>(`/remakes/${id}/clips/${clipId}/generate`, json("POST")),
  cancelClip: (id: string, clipId: string) => call<RemakeProject>(`/remakes/${id}/clips/${clipId}/cancel`, json("POST")),
  assemble: (id: string) => call<RemakeProject>(`/remakes/${id}/assemble`, json("POST")),
};
