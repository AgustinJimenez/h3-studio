import {
  VideoSchema,
  VideoSummarySchema,
  CharacterSchema,
  ClipSchema,
  OptionsSchema,
  ModelStatusSchema,
  ActiveJobSchema,
  ImageProviderSchema,
  PromptTagSchema,
  AnimateJobSchema,
  PresetSchema,
  LibraryEntrySchema,
  type Video,
  type VideoSummary,
  type Character,
  type Clip,
  type Options,
  type ModelStatus,
  type ActiveJob,
  type ImageProvider,
  type PromptTag,
  type AnimateJob,
  type QaReport,
  type Preset,
  type LibraryEntry,
} from "../schemas";

// Derived from wherever this page was loaded from, so the same build works
// both on localhost and when opened from another device on the LAN (the
// backend always listens on the same port, just reached via a different host).
export const API_BASE = `http://${window.location.hostname}:8787`;

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail ? JSON.stringify(body.detail) : detail;
    } catch {
      // ignore, keep statusText
    }
    throw new Error(`${res.status} ${detail}`);
  }
  if (res.status === 204) return null as T;
  return res.json();
}

export function mediaUrl(url?: string | null): string | null {
  if (!url) return null;
  return `${API_BASE}${url}`;
}

export function referencePreviewUrl(path?: string | null): string | null {
  if (!path) return null;
  return `${API_BASE}/reference-preview?path=${encodeURIComponent(path)}`;
}

export const api = {
  getOptions: async (modelType?: string | null): Promise<Options> =>
    OptionsSchema.parse(await request(`/options${modelType ? `?model_type=${encodeURIComponent(modelType)}` : ""}`)),

  listVideos: async (): Promise<VideoSummary[]> =>
    VideoSummarySchema.array().parse(await request("/videos")),
  createVideo: async (body: { title: string; template_settings?: Record<string, unknown>; base_prompt?: Record<string, unknown> }): Promise<Video> =>
    VideoSchema.parse(await request("/videos", { method: "POST", body: JSON.stringify(body) })),
  getVideo: async (id: string): Promise<Video> => VideoSchema.parse(await request(`/videos/${id}`)),
  updateVideo: async (id: string, body: Record<string, unknown>): Promise<Video> =>
    VideoSchema.parse(await request(`/videos/${id}`, { method: "PUT", body: JSON.stringify(body) })),
  deleteVideo: (id: string) => request(`/videos/${id}`, { method: "DELETE" }),

  createClip: async (videoId: string, body: Partial<Clip>): Promise<Clip> =>
    ClipSchema.parse(await request(`/videos/${videoId}/clips`, { method: "POST", body: JSON.stringify(body) })),
  updateClip: async (videoId: string, clipId: string, body: Partial<Clip>): Promise<Clip> =>
    ClipSchema.parse(await request(`/videos/${videoId}/clips/${clipId}`, { method: "PUT", body: JSON.stringify(body) })),
  deleteClip: (videoId: string, clipId: string) => request(`/videos/${videoId}/clips/${clipId}`, { method: "DELETE" }),
  reorderClips: (videoId: string, clipIds: string[]) =>
    request(`/videos/${videoId}/clips/reorder`, { method: "PATCH", body: JSON.stringify({ clip_ids: clipIds }) }),
  uploadControlVideo: async (clipId: string, file: File): Promise<{ path: string }> => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${API_BASE}/clips/${clipId}/control-video/upload`, { method: "POST", body: form });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const data = await res.json();
        detail = data.detail ? JSON.stringify(data.detail) : detail;
      } catch {
        // keep statusText
      }
      throw new Error(`${res.status} ${detail}`);
    }
    return res.json();
  },
  controlVideoFromSwap: (clipId: string, body: { swap_id: string; first_scene: number; last_scene: number; size: number; frames?: number }): Promise<{ path: string }> =>
    request(`/clips/${clipId}/control-video/from-swap`, { method: "POST", body: JSON.stringify(body) }),
  useClipTake: (clipId: string, takeId: string) => request<{ ok: boolean }>(`/clips/${clipId}/history/${takeId}/use`, { method: "POST" }),
  upscaleClip: (clipId: string, scale: number) => request<{ job_id: string; status: string }>(`/clips/${clipId}/upscale`, { method: "POST", body: JSON.stringify({ scale }) }),
  trimCharacterReference: async (videoId: string, characterId: string, referenceId: string, start: number, end: number): Promise<Character> =>
    CharacterSchema.parse(
      await request(`/videos/${videoId}/characters/${characterId}/references/${referenceId}/trim`, { method: "POST", body: JSON.stringify({ start, end }) })
    ),
  trimShotReference: async (clipId: string, referenceId: string, start: number, end: number): Promise<Clip> =>
    ClipSchema.parse(await request(`/clips/${clipId}/shot-references/${referenceId}/trim`, { method: "POST", body: JSON.stringify({ start, end }) })),
  listPresets: async (): Promise<Preset[]> => PresetSchema.array().parse(await request("/presets")),
  createPreset: async (body: { name: string; resolution: string; model_preset: string }): Promise<Preset> =>
    PresetSchema.parse(await request("/presets", { method: "POST", body: JSON.stringify(body) })),
  deletePreset: (id: string) => request(`/presets/${id}`, { method: "DELETE" }),
  clipLoras: (clipId: string) => request<{ model_type: string; supported: boolean; loras: string[] }>(`/clips/${clipId}/loras`),
  loraLibrary: () =>
    request<{
      wangp_dir: string;
      comfy_dir: string;
      wangp: { name: string; size_mb: number; modified: number; used_in: string[] }[];
      comfy: { name: string; size_mb: number; modified: number }[];
    }>("/loras/library"),
  listLibrary: async (): Promise<LibraryEntry[]> => LibraryEntrySchema.array().parse(await request("/library")),
  saveToLibrary: async (videoId: string, characterId: string): Promise<LibraryEntry> =>
    LibraryEntrySchema.parse(await request("/library", { method: "POST", body: JSON.stringify({ video_id: videoId, character_id: characterId }) })),
  addLibraryEntryToVideo: async (entryId: string, videoId: string): Promise<Character> =>
    CharacterSchema.parse(await request(`/library/${entryId}/add-to-video`, { method: "POST", body: JSON.stringify({ video_id: videoId }) })),
  pullFromLibrary: async (videoId: string, characterId: string): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}/library/pull`, { method: "POST" })),
  pushToLibrary: async (videoId: string, characterId: string): Promise<LibraryEntry> =>
    LibraryEntrySchema.parse(await request(`/videos/${videoId}/characters/${characterId}/library/push`, { method: "POST" })),
  deleteLibraryEntry: (entryId: string) => request(`/library/${entryId}`, { method: "DELETE" }),
  uploadSoundtrack: async (videoId: string, file: File, start: number) => {
    const form = new FormData();
    form.append("start", String(start));
    form.append("file", file);
    const res = await fetch(`${API_BASE}/videos/${videoId}/soundtrack/upload`, { method: "POST", body: form });
    if (!res.ok) throw new Error(`${res.status} ${(await res.json().catch(() => ({ detail: res.statusText }))).detail}`);
    return res.json();
  },
  updateSoundtrack: (videoId: string, trackId: string, body: { start?: number; volume?: number }) =>
    request(`/videos/${videoId}/soundtrack/${trackId}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteSoundtrack: (videoId: string, trackId: string) => request(`/videos/${videoId}/soundtrack/${trackId}`, { method: "DELETE" }),
  setReferenceRole: async (
    clipId: string,
    body: { path: string; role: string; character_id?: string | null; from_character_id?: string | null; note?: string }
  ): Promise<Clip> => ClipSchema.parse(await request(`/clips/${clipId}/reference-role`, { method: "POST", body: JSON.stringify(body) })),
  extendClip: async (clipId: string, mode: "continue" | "last_frame" | "new" = "continue"): Promise<Clip> =>
    ClipSchema.parse(await request(`/clips/${clipId}/extend`, { method: "POST", body: JSON.stringify({ mode }) })),
  firstFrameFromPrevious: async (clipId: string): Promise<Clip> =>
    ClipSchema.parse(await request(`/clips/${clipId}/first-frame-from-previous`, { method: "POST" })),
  renderClipStills: (clipId: string, count: number) =>
    request<{ ok: boolean; stills: string[] }>(`/clips/${clipId}/stills`, { method: "POST", body: JSON.stringify({ seed: -1, count }) }),
  deleteClipStill: (clipId: string, stillId: string) => request(`/clips/${clipId}/stills/${stillId}`, { method: "DELETE" }),
  generateClip: (clipId: string) => request<{ job_id: string; status: string }>(`/clips/${clipId}/generate`, { method: "POST" }),
  analyzeClip: (clipId: string): Promise<QaReport> => request(`/clips/${clipId}/analyze`, { method: "POST" }),
  unloadModel: () => request<{ ok: boolean }>("/unload-model", { method: "POST" }),
  getCharacterImageProviders: async (): Promise<ImageProvider[]> =>
    ImageProviderSchema.array().parse(((await request("/character-images/options")) as { providers: unknown }).providers),
  cancelJob: async (jobId: string): Promise<void> => {
    await request(`/jobs/${jobId}/cancel`, { method: "POST" });
  },
  listActiveJobs: async (): Promise<ActiveJob[]> => ActiveJobSchema.array().parse(await request("/jobs/active")),
  getModelStatus: async (): Promise<ModelStatus> => ModelStatusSchema.parse(await request("/model-status")),
  loadModel: (modelType: string) =>
    request<{ ok: boolean; model_type: string }>("/load-model", { method: "POST", body: JSON.stringify({ model_type: modelType }) }),
  openVideoFolder: (videoId: string) => request<{ ok: boolean }>(`/videos/${videoId}/open-folder`, { method: "POST" }),
  concatVideo: async (videoId: string): Promise<Video> =>
    VideoSchema.parse(await request(`/videos/${videoId}/concat`, { method: "POST" })),

  createCharacter: async (videoId: string, body: Partial<Character>): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters`, { method: "POST", body: JSON.stringify(body) })),
  getCharacter: async (videoId: string, characterId: string): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}`)),
  updateCharacter: async (videoId: string, characterId: string, body: Record<string, unknown>): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}`, { method: "PUT", body: JSON.stringify(body) })),
  deleteCharacter: (videoId: string, characterId: string) => request(`/videos/${videoId}/characters/${characterId}`, { method: "DELETE" }),

  addReference: async (videoId: string, characterId: string, body: { type: string; path: string; note?: string }): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}/references`, { method: "POST", body: JSON.stringify(body) })),
  uploadReference: async (videoId: string, characterId: string, type: string, file: File, note?: string): Promise<Character> => {
    const form = new FormData();
    form.append("type", type);
    form.append("note", note ?? "");
    form.append("file", file);
    const res = await fetch(`${API_BASE}/videos/${videoId}/characters/${characterId}/references/upload`, { method: "POST", body: form });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const data = await res.json();
        detail = data.detail ? JSON.stringify(data.detail) : detail;
      } catch {
        // ignore, keep statusText
      }
      throw new Error(`${res.status} ${detail}`);
    }
    return CharacterSchema.parse(await res.json());
  },
  // An image from the user's machine added to one clip's own references (shot references)
  uploadShotReference: async (videoId: string, clipId: string, file: File, note: string): Promise<Clip> => {
    const form = new FormData();
    form.append("note", note);
    form.append("file", file);
    const res = await fetch(`${API_BASE}/videos/${videoId}/clips/${clipId}/shot-references/upload`, { method: "POST", body: form });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const data = await res.json();
        detail = data.detail ? JSON.stringify(data.detail) : detail;
      } catch {
        // ignore, keep statusText
      }
      throw new Error(`${res.status} ${detail}`);
    }
    return ClipSchema.parse(await res.json());
  },
  // A new place from a frame of a finished clip: Qwen removes the people and the empty room becomes the place's picture
  placeFromFrame: async (videoId: string, body: { clip_id: string; seconds: number; name: string; description?: string }): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/places/from-frame`, { method: "POST", body: JSON.stringify(body) })),
  deleteReference: (videoId: string, characterId: string, referenceId: string) =>
    request(`/videos/${videoId}/characters/${characterId}/references/${referenceId}`, { method: "DELETE" }),
  upscaleReference: (videoId: string, characterId: string, referenceId: string) =>
    request<{ job_id: string; status: string }>(`/videos/${videoId}/characters/${characterId}/references/${referenceId}/upscale`, { method: "POST" }),

  createReferenceVideo: async (videoId: string, characterId: string, body: Record<string, unknown>): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}/reference-videos`, { method: "POST", body: JSON.stringify(body) })),
  updateReferenceVideo: async (videoId: string, characterId: string, referenceVideoId: string, body: Record<string, unknown>): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}/reference-videos/${referenceVideoId}`, { method: "PUT", body: JSON.stringify(body) })),
  deleteReferenceVideo: (videoId: string, characterId: string, referenceVideoId: string) =>
    request(`/videos/${videoId}/characters/${characterId}/reference-videos/${referenceVideoId}`, { method: "DELETE" }),
  generateReferenceVideo: (characterId: string, referenceVideoId: string) =>
    request<{ job_id: string; status: string }>(`/characters/${characterId}/reference-videos/${referenceVideoId}/generate`, { method: "POST" }),
  upscaleReferenceVideo: (characterId: string, referenceVideoId: string) =>
    request<{ job_id: string; status: string }>(`/characters/${characterId}/reference-videos/${referenceVideoId}/upscale`, { method: "POST" }),
  captureReferenceFrame: async (characterId: string, referenceVideoId: string, body: { timestamp: number; source?: string; note?: string }): Promise<Character> =>
    CharacterSchema.parse(await request(`/characters/${characterId}/reference-videos/${referenceVideoId}/capture-frame`, { method: "POST", body: JSON.stringify(body) })),

  generateCharacterImages: async (
    videoId: string,
    characterId: string,
    body: { prompt: string; source_paths: string[]; seed: number; count: number; aspect: string }
  ): Promise<Character> =>
    CharacterSchema.parse(await request(`/videos/${videoId}/characters/${characterId}/generated-images`, { method: "POST", body: JSON.stringify(body) })),
  deleteCharacterImage: (videoId: string, characterId: string, imageId: string) =>
    request(`/videos/${videoId}/characters/${characterId}/generated-images/${imageId}`, { method: "DELETE" }),
  useCharacterImageAsReference: async (videoId: string, characterId: string, imageId: string, note = ""): Promise<Character> =>
    CharacterSchema.parse(
      await request(`/videos/${videoId}/characters/${characterId}/generated-images/${imageId}/use-as-reference`, { method: "POST", body: JSON.stringify({ note }) })
    ),

  listPromptTags: async (): Promise<PromptTag[]> => PromptTagSchema.array().parse(await request("/prompt-tags")),
  createPromptTag: async (body: { name: string; key: string; body: string }): Promise<PromptTag> =>
    PromptTagSchema.parse(await request("/prompt-tags", { method: "POST", body: JSON.stringify(body) })),
  updatePromptTag: async (id: string, body: Partial<{ name: string; key: string; body: string }>): Promise<PromptTag> =>
    PromptTagSchema.parse(await request(`/prompt-tags/${id}`, { method: "PUT", body: JSON.stringify(body) })),
  deletePromptTag: (id: string) => request(`/prompt-tags/${id}`, { method: "DELETE" }),

  listAnimateJobs: async (): Promise<AnimateJob[]> => AnimateJobSchema.array().parse(await request("/animate-jobs")),
  createAnimateJob: async (body: Partial<AnimateJob>): Promise<AnimateJob> =>
    AnimateJobSchema.parse(await request("/animate-jobs", { method: "POST", body: JSON.stringify(body) })),
  updateAnimateJob: async (id: string, body: Partial<AnimateJob>): Promise<AnimateJob> =>
    AnimateJobSchema.parse(await request(`/animate-jobs/${id}`, { method: "PUT", body: JSON.stringify(body) })),
  deleteAnimateJob: (id: string) => request(`/animate-jobs/${id}`, { method: "DELETE" }),
  generateAnimateJob: (id: string) => request<{ job_id: string; status: string }>(`/animate-jobs/${id}/generate`, { method: "POST" }),
};
