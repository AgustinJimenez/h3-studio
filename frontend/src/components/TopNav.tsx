import { useEffect, useRef, useState } from "react";
import { Link, useRouterState } from "@tanstack/react-router";
import { Boxes, Clapperboard, Film, FolderOpen, GalleryHorizontalEnd, HelpCircle, Image as ImageIcon, Play, Repeat, Settings, Sparkles } from "lucide-react";
import PromptGuideDialog from "./PromptGuideDialog";
import { useOptions, useModelStatus, useLoadModel, useUnloadModel, useActiveJobs } from "../lib/queries";

// The last video opened in Video Studio (pages/VideoDetail stores it), so the tab returns to it.
export function rememberVideo(id: string) {
  try {
    localStorage.setItem("lastVideo", id);
  } catch {
    // per-viewer convenience only
  }
}

function lastVideo(): string | null {
  try {
    return localStorage.getItem("lastVideo");
  } catch {
    return null;
  }
}

export default function TopNav() {
  const path = useRouterState({ select: (s) => s.location.pathname });
  const videoId = /^\/videos\/([^/]+)/.exec(path)?.[1] ?? lastVideo();
  const tabs = [
    { label: "Image Studio", icon: ImageIcon, to: "/image-studio", match: (p: string) => p.startsWith("/image-studio") },
    {
      label: "Video Studio",
      icon: Clapperboard,
      to: videoId ? "/videos/$id" : "/",
      params: videoId ? { id: videoId } : undefined,
      match: (p: string) => p.startsWith("/videos/"),
    },
    { label: "Assets", icon: Boxes, to: "/assets", match: (p: string) => p.startsWith("/assets") },
    { label: "LoRA", icon: Sparkles, to: "/loras", match: (p: string) => p.startsWith("/loras") },
    { label: "Gallery", icon: GalleryHorizontalEnd, to: "/gallery", match: (p: string) => p.startsWith("/gallery") },
    { label: "Projects", icon: FolderOpen, to: "/", match: (p: string) => p === "/" },
    { label: "Swaps", icon: Repeat, to: "/swaps", match: (p: string) => p.startsWith("/swaps") },
    { label: "Remake", icon: Film, to: "/remakes", match: (p: string) => p.startsWith("/remakes") },
  ];
  const { data: options } = useOptions();
  const { data: status } = useModelStatus();
  const { data: jobs } = useActiveJobs();
  const loadModel = useLoadModel();
  const unloadModel = useUnloadModel();
  const [selected, setSelected] = useState<string>("");
  const [guideOpen, setGuideOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsRef = useRef<HTMLDivElement>(null);
  // Close the model menu on a click anywhere else.
  useEffect(() => {
    if (!settingsOpen) return;
    const close = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (settingsRef.current?.contains(target) || target.closest("[title='Model (load / unload)']")) return;
      setSettingsOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [settingsOpen]);
  const userPicked = useRef(false);

  const modelTypes = options?.model_types ?? [];
  const loadedModelType = status?.model_type ?? null;
  const loadedModel = modelTypes.find((m) => m.model_type === loadedModelType);
  // Swaps, H3 stills and ComfyUI character images render in ComfyUI, a separate process: WanGP shows nothing loaded
  // (the app even unloads it for them), so without this the header read "No model loaded" while the queue was busy.
  const running = jobs?.find((j) => j.status === "running");
  const comfyBusy = !loadedModelType && !!running && ["swap", "remake", "clip_still", "character_image"].includes(running.kind ?? "");

  // Follow whatever's actually loaded until the user manually picks a model
  // themselves -- options and model-status resolve independently, so this
  // can't just be a one-time "if nothing selected yet" default.
  useEffect(() => {
    if (userPicked.current || modelTypes.length === 0) return;
    setSelected(loadedModelType ?? modelTypes[0].model_type);
  }, [modelTypes, loadedModelType]);

  return (
    <div className="sticky top-0 z-40 flex flex-nowrap items-center gap-3 overflow-x-auto whitespace-nowrap border-b border-border bg-bg px-4 py-2 text-sm">
      <Link to="/" className="flex shrink-0 items-center gap-2 font-semibold text-text-h no-underline">
        <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-accent text-accent-text">
          <Play size={14} />
        </span>
        H3 Studio
      </Link>
      <nav className="ml-3 flex shrink-0 items-center gap-1">
        {tabs.map((t) => {
          const Icon = t.icon;
          const active = t.match(path);
          return (
            <Link
              key={t.label}
              to={t.to as "/"}
              params={t.params as never}
              className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 no-underline ${active ? "bg-accent text-accent-text" : "text-text-muted hover:bg-bg-alt hover:text-text-h"}`}
            >
              <Icon size={15} />
              {t.label}
            </Link>
          );
        })}
      </nav>

      <div className="ml-auto flex flex-nowrap items-center gap-1.5">
        <span
          className="flex max-w-[14rem] items-center gap-1.5 truncate text-xs text-text-muted"
          title={
            loadedModelType
              ? `Currently loaded: ${loadedModelType}`
              : comfyBusy
                ? `ComfyUI is rendering: ${running?.label ?? ""} (WanGP has no model loaded)`
                : "No model currently loaded in GPU/RAM"
          }
        >
          <span
            className={`inline-block h-2 w-2 shrink-0 rounded-full ${loadedModelType ? "bg-emerald-400" : comfyBusy ? "animate-pulse bg-amber-400" : "bg-zinc-600"}`}
          />
          <span className="truncate">
            {loadedModel ? loadedModel.name : loadedModelType ?? (comfyBusy ? "ComfyUI: rendering" : "No model loaded")}
          </span>
        </span>
        <button type="button" className="flex items-center border-0 bg-transparent p-2" title="H3 prompt guide" onClick={() => setGuideOpen(true)}>
          <HelpCircle size={18} />
        </button>
        <button
          type="button"
          className={`flex items-center border-0 p-2 ${settingsOpen ? "bg-accent/20" : "bg-transparent"}`}
          title="Model (load / unload)"
          onClick={() => setSettingsOpen(!settingsOpen)}
        >
          <Settings size={18} className="text-accent" />
        </button>
      </div>
      {settingsOpen && (
        // Fixed, so the header's horizontal scroll can't clip it.
        <div ref={settingsRef} className="panel fixed right-4 top-14 z-50 flex w-80 flex-col gap-2.5 whitespace-normal p-3 text-sm shadow-xl">
          <span className="font-semibold text-text-h">Model</span>
          <span className="text-xs text-text-muted">
            {loadedModelType ? `Loaded: ${loadedModel?.name ?? loadedModelType}` : "Nothing loaded. Generations load what they need on their own."}
          </span>
          <select
            value={selected}
            onChange={(e) => {
              userPicked.current = true;
              setSelected(e.target.value);
            }}
            className="text-xs"
          >
            {modelTypes.map((m) => (
              <option key={m.model_type} value={m.model_type}>
                {m.name}
              </option>
            ))}
          </select>
          {loadedModelType ? (
            <button className="py-1.5" disabled={unloadModel.isPending} onClick={() => unloadModel.mutate()} title="Frees the GPU and RAM the model holds">
              Unload model
            </button>
          ) : (
            <button className="py-1.5" disabled={!selected || loadModel.isPending} onClick={() => loadModel.mutate(selected)} title="Loads it now (a generation would load it anyway)">
              Load model
            </button>
          )}
        </div>
      )}
      <PromptGuideDialog open={guideOpen} onOpenChange={setGuideOpen} />
    </div>
  );
}
