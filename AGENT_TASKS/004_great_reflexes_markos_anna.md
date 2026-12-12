# Great reflexes (Markos + Anna) + part 2 (Markos poses)

**Status:** paused 2026-10-31, waiting for the user's review of the part 1 + part 2 preview.

## Ids and files

- Part 1 swap project `afda0da5f04d45648e2a7f17e5754e67` ("Great reflexes (Markos + Anna)"), masked V1.5 + SAM, 16 scenes, preview approved by the user.
  - Approved preview: `backend/data/swaps/great-reflexes-markos-anna-afda0da5/final/great-reflexes-markos-anna.mp4` (576x576, 339 frames).
  - **1080p finish done**: `Downloads/overnight_2026-10-29/great_reflexes/great_reflexes_markos_anna_1080.mp4` (1080x1080, 339 frames, source audio). Open-H3 2-step at 2x (576 -> 1152, ~3 min per scene) then Lanczos to 1080; per-scene files in `.../great_reflexes/open_h3/`.
  - Script: scratchpad `reflex/openh3_reflex.py` (drafts cut from the app's assembly by `frames_24`; hand-written prompts for the 4 unswapped scenes).
- Part 2 swap project `3c32977e29d344d687fd35dde43a5dbc` ("Great reflexes part 2 (Markos poses)"): the 14.0 s-end pose montage of Instagram post DeMdKYJIH45 (yt-dlp, no login), cropped 716x716 at x=280 (the GLORIFY DEV logo is outside the crop) to 576x576/30 fps with its own music. 11 shots, cuts `[17,31,47,68,88,105,126,148,166,189]`, Markos in every shot ("man"), `markos` (full) or `markos_cu` (close-ups), outfit = his photo's (Boca jersey, CABJ bucket hat, black shorts; the user said no suit). Setup script: scratchpad `ig/setup2.py`.
  - Preview rendered and assembled (166 frames, 6.92 s). Joined preview of both parts sent to the user: `Downloads/overnight_2026-10-29/great_reflexes/great_reflexes_markos_anna_with_poses_preview.mp4` (505 frames, 21.0 s, each part with its own audio).
  - Known: sponsor text garbles ("BATAR"); in the ranch shots a dark shape (the source's jacket) stays over his shoulder.

## Next (after the user reviews)

1. Fix whatever the user flags in part 2 (e.g. the ranch hand, re-render only those scenes).
2. Open-H3 1080 finish of part 2: run `openh3_reflex.py` adapted to the part 2 project id/folder/film (same 576 -> 1152 -> 1080).
3. Join part 1 1080 + part 2 1080, each with its own audio (`apad=whole_dur` + `atrim`, no `-shortest`: it dropped the last 2 frames of part 1). Verify 505 frames.
