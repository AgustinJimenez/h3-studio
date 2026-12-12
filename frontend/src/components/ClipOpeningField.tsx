import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../lib/api";
import StartFramePicker from "./StartFramePicker";
import { ContinueFields } from "./ClipQualityField";
import type { Character, Clip } from "../schemas";

type Opening = "independent" | "first" | "continue";

const CHOICES: { value: Opening; label: string; hint: string }[] = [
  { value: "independent", label: "Independent", hint: "A new shot from the prompt and references only" },
  { value: "first", label: "Opens on a first frame", hint: "A new shot that starts exactly on an image: a still of this clip, or any generated image (a cut)" },
  { value: "continue", label: "Continues a clip", hint: "Real video continuation: the camera carries on from the end of an earlier clip (no cut)" },
];

// How the clip starts: from nothing, on a first frame (a cut), or carrying on from an earlier clip (no cut). The last two
// are kept exclusive here: a first frame resets the shot, so it can't also continue the previous camera.
export default function ClipOpeningField({
  videoId,
  clip,
  clips,
  characters,
  isFirst,
  onChange,
  showPicker = true,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  characters: Character[];
  isFirst: boolean;
  onChange: (body: Partial<Clip>) => void;
  showPicker?: boolean; // false where the first-frame picker lives elsewhere (the Image Tools tab)
}) {
  const stored: Opening = clip.continue_from_previous ? "continue" : clip.start_frame_path ? "first" : "independent";
  // "Opens on a first frame" with no frame picked yet only exists here until one is chosen.
  const [picking, setPicking] = useState(false);
  const [taking, setTaking] = useState(false);
  const qc = useQueryClient();
  const previous = clips.find((c) => c.order === clip.order - 1);
  const previousDone = previous?.status === "done" && !!previous.output_path;

  async function takePreviousLast() {
    setTaking(true);
    try {
      await api.firstFrameFromPrevious(clip.id);
      await qc.invalidateQueries({ queryKey: ["video", videoId] });
      toast.success("First frame: the previous clip's last frame");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setTaking(false);
    }
  }
  const mode: Opening = stored === "independent" && picking ? "first" : stored;

  function choose(next: Opening) {
    setPicking(next === "first");
    if (next === "independent") onChange({ continue_from_previous: false, start_frame_path: "" });
    if (next === "first") onChange({ continue_from_previous: false });
    if (next === "continue")
      // H3 needs 17n+5 frames of context: without a valid count the generation fails ("got 1").
      onChange({ continue_from_previous: true, start_frame_path: "", ...(clip.continuation_keep_frames ? {} : { continuation_keep_frames: 5 }) });
  }

  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-1 opacity-75">Opening</span>
        {CHOICES.map((c) => {
          const disabled = c.value === "continue" && isFirst;
          return (
            <button
              key={c.value}
              type="button"
              disabled={disabled}
              title={disabled ? "The first clip has nothing to continue" : c.hint}
              onClick={() => choose(c.value)}
              className={`px-2.5 py-1 text-xs ${mode === c.value ? "border-accent bg-accent/20 text-text-h" : "opacity-75"}`}
            >
              {c.label}
            </button>
          );
        })}
      </div>
      {mode === "first" && (
        <button
          type="button"
          className="self-start py-1 text-xs"
          disabled={!previousDone || taking}
          title={previousDone ? "Take the previous clip's last frame (its current take) as this clip's first frame: a cut that starts exactly where that shot ended" : "The previous clip has no finished take yet"}
          onClick={takePreviousLast}
        >
          {taking ? "Taking the frame…" : "Use the previous clip's last frame"}
        </button>
      )}
      {mode === "first" && !showPicker && (
        <span className="text-xs opacity-70">
          {clip.start_frame_path ? "First frame chosen. " : "No first frame chosen yet. "}Pick or render one in Image Tools.
        </span>
      )}
      {mode === "first" && showPicker && (
        <StartFramePicker videoId={videoId} clip={clip} characters={characters} onChange={(path) => onChange({ start_frame_path: path })} />
      )}
      {mode === "continue" && <ContinueFields clip={clip} clips={clips} onChange={onChange} />}
    </div>
  );
}
