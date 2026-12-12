import { useNavigate, useRouterState } from "@tanstack/react-router";
import { Boxes, Film, Layers, PencilLine, Sparkles } from "lucide-react";
import { requestStudioFocus, type StudioTarget } from "../lib/studioFocus";

function lastVideo(): string | null {
  try {
    return localStorage.getItem("lastVideo");
  } catch {
    return null;
  }
}

// The design's left icon rail (wide screens): Create (the Video Studio editor), Story (its timeline), Assets, LoRA and
// Presets (the editor's presets section).
export default function SideRail() {
  const navigate = useNavigate();
  const path = useRouterState({ select: (s) => s.location.pathname });
  const onVideo = /^\/videos\/[^/]+$/.test(path);
  const videoId = /^\/videos\/([^/]+)/.exec(path)?.[1] ?? lastVideo();

  async function openStudio(target?: StudioTarget) {
    if (!onVideo) {
      if (!videoId) {
        await navigate({ to: "/" });
        return;
      }
      await navigate({ to: "/videos/$id", params: { id: videoId } });
    }
    if (target) requestStudioFocus(target);
    else window.scrollTo({ top: 0, behavior: "smooth" });
  }

  const items = [
    { label: "Create", icon: PencilLine, active: onVideo, run: () => openStudio() },
    { label: "Story", icon: Film, active: false, run: () => openStudio("timeline") },
    { label: "Assets", icon: Boxes, active: path.startsWith("/assets"), run: () => navigate({ to: "/assets" }) },
    { label: "LoRA", icon: Sparkles, active: path.startsWith("/loras"), run: () => navigate({ to: "/loras" }) },
    { label: "Presets", icon: Layers, active: false, run: () => openStudio("presets") },
  ];

  return (
    <aside className="sticky top-[49px] hidden h-[calc(100vh-49px)] w-[76px] shrink-0 flex-col gap-2 border-r border-border px-1.5 py-3 lg:flex">
      {items.map(({ label, icon: Icon, active, run }) => (
        <button
          key={label}
          type="button"
          onClick={run}
          title={label === "Story" ? "The timeline of the current video" : label === "Presets" ? "Size and model presets of the current clip" : label}
          className={`flex flex-col items-center gap-1.5 border-0 px-1 py-2.5 text-[11px] ${active ? "bg-accent/25 text-text-h" : "bg-transparent text-text-muted hover:text-text-h"}`}
        >
          <Icon size={18} />
          {label}
        </button>
      ))}
    </aside>
  );
}
