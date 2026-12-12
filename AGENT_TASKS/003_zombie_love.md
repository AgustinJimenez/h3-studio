# Zombie love (short film, built shot by shot)

**Status:** In progress (2026-10-06). Draft size only so far (512x288, PDD 8-step). Original online prompt, the role swap and the first shot list: `docs/drafts/zombie_love_prompt_reference.md`.

## Story and roles

Markos holds the gun, crying; Nuara is the zombie in the kitchen (healthy in the memories). Markos wears his Boca Juniors outfit (navy/yellow jersey, bucket hat, black shorts) in **every** shot, memories included.

## Ids

- Video `ea9e4fb152c1472fa608230fc9ccef55`, folder `backend/data/videos/zombie-love-ea9e4fb1/`. WanGP: the backend currently runs on the v17.10 worktree (`WANGP_ROOT=E:\repo\wan2gp-v17`, ~1/3 faster); depth clips elsewhere need `pre-v17-backup`.
- Characters: Markos `df3edf16312a4ab88bf46833cfc64491` (real photo; its "QATAR AIRWAYS" sponsor comes out as garbled text, a plain-band wording helps), Nuara (infected) `bb6f202ff4c84b8e8589f1b1778c3f84` (bloody RE2-style Qwen edit), Kitchen `d52b8d7e...` (not used: it put a stray wall behind Nuara).
- The kitchen scene is ONE continuous take over four clips, each continuing the previous one (22-39 context frames); the camera moves between them instead of cutting:
  1. `02e0fcc3...` 294f, seed 3001: Markos aims, camera circles to over his shoulder at Nuara by the window.
  2. `0b8f97ff...` 243f, seed 3040: camera moves past his shoulder to her face; she snarls; then the camera circles around her and ends behind her shoulder looking at Markos (H3 kept opening clip 3 from there, so the swing lives at the end of clip 2).
  3. `b06c9e91...` 260f, seed 3054, keep 39, Frame from a clip = clip 1 start cropped to the window (keeps Markos's side of the room): camera travels to Markos; tear, eyes close, gun down, pull back only until his hands reach the frame edges (waist up), 2 s hold.
  4. `b8d44c7a...` 209f, seed 3073: camera swings to the side while both hold still, then she charges and leaps into him (the original's side-view pose: his chin up, arms wide, gun hanging), they fall wrapped together, close on the floor.
- Regenerating a clip means regenerating every clip after it (they continue its ending).

## Status (2026-10-07)

- Draft (512x288) complete, 11 clips: kitchen take 1-4 (4 ends on the catch: she leaps into his arms, cut), memories 5-11 (5 = match cut in the field, he holds her and they fall in the grass; 6 Nuara close-up hand on cheek; 7 Markos close-up; 8 grass-stem laugh; 9 running hand in hand; 10 sunset head on shoulder; 11 final wide, `trim_start_frames` 26 cuts a stray kitchen opener). Draft copy: `Downloads/zombie_love/zombie_love_draft_512x288.mp4`.
- Healthy Nuara character: `a07d8f2e8fa34906ae3f0a7eb9316a6d` (photo `personajes_tipy/nuara.jpg`, cream blouse + jeans).
- High res (1280x704, PDD 8-step, WanGP v17) started: every clip's `resolution_override` = 1280x704. Clips 2-4 must be queued one by one after the previous one finishes (a continuation reads the previous clip's current take when it is queued); the scratch script `chain_hires.sh` did that.
- Swap project "Zombie love (swap)" (`/swaps`, id `153efe5e6d24425c92db234e72555b9a`) on the original video: 13 shots with exact cuts, cast Markos / Nuara (zombie, the bloody edit) / Nuara (healthy photo), preview run queued. Then Viggle + Face Refiner per scene, then final.

## Status, later on 2026-10-07

- High res done: all 11 clips at 1280x704, joined: `Downloads/zombie_love/zombie_love_hires_1280x704.mp4` (73.4 s). Seams 2-3 and 3-4 are clean.
- Clip 4 at high res: the tackle came out as a hug (she runs the last metres and wraps her arms around him, he stays standing), filmed from a new side angle of the kitchen.
- Clip 10 (sunset): Markos holds a pistol. Cause: the video's shared summary says "Markos aims a pistol at Nuara", which every memory clip also receives. Fix if wanted: per-clip wording, or a summary without the pistol, then regenerate clip 10 only (History keeps the old take).
- Swap: preview (854x480, 4 steps) assembled: `Downloads/zombie_love/zombie_love_swap_preview.mp4`; both swaps work in every scene, with turbo artifacts (yellow streaks/glow around Markos in scenes 1, 2, 5; green cast in the memories). Final pass (20 steps) queued for all 18 passes.
- Background scripts got stopped by Claude Code for low RAM (the backend held most of it): press Unload model between long runs.

## Next

1. User review of the high-res film (tackle in clip 4, pistol in clip 10, kitchen layout in clip 4 vs clip 1).
2. Swap: review the final, assemble; Viggle + Face Refiner comparison on a few scenes (Viggle needs no active pass in that scene).
3. Optional FlashVSR x1.5 of the film to 1080p.

## Learned on this video

- **Cuts lose the room; camera moves keep it.** Separate clips per angle (or in-clip cuts) kept changing the kitchen and where people stood. A continuation chain where the camera travels between the characters kept it. If a continuation opens with a jump, describe the move from the exact last frame ("it opens exactly on the close-up of ...") and give more context frames (39).
- **Clones come from people in reference images and from big angle changes:** a frame reference showing Nuara made a second Nuara after a cut, twice; a camera arc while she walked in from the side did too. A static camera with her entering from behind it did not.

- **A join between two generations is visible**: a start frame alone freezes motion (a still carries none); continuation (`keep_frames` 22) carries motion but the opening comes out ~5% darker and softer, and `sliding_window_color_correction_strength: 1` changed nothing (byte-identical output). A continuous camera move belongs in **one** clip.
- **Cuts with room continuity**: one clip with two named fixed cameras ("CAMERA A ... CAMERA B", `[Shot N] At MM:SS.mmm`) kept the kitchen identical across the cut, the "Superman clip" recipe. Separate clips per angle drifted (different wall, different height relation).
- **The Kitchen plate put an out-of-place pale wall/pillar behind Nuara** in every take; without it, the prompt's kitchen is consistent with the opening on Markos.
- Wording that described a door "beside her" that the other camera never showed made the cameras disagree: describe the room once, the same for every camera.
- Shot refs can now be videos (`POST .../shot-references/upload` or "Another clip" in Shot setup), cited as `<Video N>`: clip 1 as a reference made the continuation's motion match.
- Stay on WanGP `pre-v17-backup`: this video needs nothing from v17 (no depth), and switching would break depth clips elsewhere.
