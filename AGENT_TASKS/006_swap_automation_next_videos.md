# Swap automation for the next videos (written 2026-11-02, after "Dance on the pier")

**Status:** not started. Context: the pier film (`AGENTS.md`, "Pier follow-up") shipped with all 19 scenes rendered at Final (736x1344, ~5.7 s/frame, 52 min total), resized to 1080x1920. The steps below were done by hand and should live in the app. In order of value:

1. **Render the whole project at Final by default** (no Preview-then-Final detour). A new take at a new size is a different take, so every scene must be re-checked once; do that once, at the end.
2. **Per-scene check strip after each render**: source / previous take / new take at 4 moments (first, 1/3, 2/3, last frame; scratchpad `pier/cmpscene.py` is the prototype). Also an automatic first-6/last-6-frame check against the source (a Tessera ghost sat in frames 0-4 and frame counts alone did not catch it). The app's VideoChat3 QA (`backend/qa.py`) only handles Video-project clips; it needs the GPU free (`session.release_model()`, ComfyUI `/free`).
3. **Expression/look sentence helper**: the framing text decides the face. "Mildly surprised ... eyes a little wide" gave a wide-eyed Final take on a calm source (scene 9); a calm, deadpan sentence fixed it. Propose the sentence from the source's expression.
4. **"Build film" button**: per scene Lanczos resize to 1080x1920 (+`unsharp=5:5:0.4`), `-frames:v <frames_24> -r 24`, concat, source audio cut to picture length, assert frame count and audio length (scratchpad `pier/join_final720`).
5. **Cut / mask setup**: manual SAM 2.1 boxes (pier scenes 1, 6, 10) and scene splits were the slowest part; a draw-a-box-on-the-frame editor for `person.track` is the missing piece.
6. **Finishers stay optional, per scene** (Tessera, Open-H3, face refiner): none were needed for the delivered film. Tessera added a ghost on scene 1; the face refiner changed expressions at strength 0.75.

Not decided: the Swaps page now has a Simple/Edit view; a Finish tab (per-scene finish choice + the check strip) is the next UI piece.

## Done 2026-11-02 (same day)
- Automatic burned-in logo removal (checkbox + detection + background job + status block), see AGENTS.md "Burned-in logo / watermark removal". Open: try ProPainter on a crop for speed; progress bar for the overlay job needs a backend restart.
- API order guards (cuts, cast, scenes, run) and a real cancel for queued swap passes.
- First look at a new project's scenes: "Preview masks" on every scene before any render (found scene 4 of the overpass reel, where the runner is lost for 46 frames, before spending any render time).

## Done 2026-11-02 (later the same day)
- Built: "Check all masks" row + suggested split + "Apply split" (item 3 and the first part of 1), tinted mask video + "Show masks" toggle, one progress row, results on top of each card with the previous generation shown during a re-render, size + fps tags, each video with its own controls, auto-crop of black bars, fast logo removal (ffmpeg delogo) as the default and the H3 redraw as an option, replace-source (a second swap on top of the finished first), real cancel for queued swap passes, API order guards.
- Still open: a per-scene compare strip after each render and the first/last-frame check (items 2, 4), an "environment change" that works (see AGENTS.md "Changing the environment"), removal of a moving object by tracking it (the cape), a Draft 320 size, a pass-chain "one person per pass" mode that does the replace-source step by itself, separating small vs late-entering as the cause of the two-person leak.
