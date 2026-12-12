# Small / far-away subjects: crop, enlarge, swap, paste back (written 2026-11-02)

**Status (2026-11-02):** BUILT in the app, untested on a real render: `scene.crop = {x,y,w,h,zoom}` (Swaps page, Edit view, "Render people larger"), `runner.crop_clip` / `runner.paste_back`, `api._crop_spec`, tests `test_swap_crop`. Still by hand: choosing the box (no auto-suggestion from the mask check yet), per-frame crop, 2x finish, manual-mask combination (refused). Originally: proven by script on one scene. Scripts (scratchpad, not in the repo): `reel3_src/small_swap.py` (the whole recipe), results in `reel3_src/small_try1|2/`. Finished film with it: `Downloads/overnight_2026-10-29/raul_lucho_reel3/reel3_raul_and_lucho_final_v2_scene5_cropswap_1324x696.mp4` (a hand splice of frames 280-306 into the assembled film: re-assembling the project in the app would drop it).

## Why
A swap redraws the person at the model's working size (~1376x704 at Final). A person ~35x50 px gets a few pixels of face and a redraw area (mask + 64 px) several times his size: three direct renders of reel 3 scene 5 gave an unchanged dark silhouette, a giant cartoon man, and again a silhouette (AGENTS.md "Tiny, dark subjects do not swap"). Cropping a box around him, enlarging it 3x (he becomes ~105-140 px) and swapping the crop gave a correct Raul (red t-shirt, jeans, same pose and size) in frames 282-296. This should also give better faces for ANY person who is not close to the camera, not only tiny ones.

## The recipe (what small_swap.py does)
1. Crop box = union of the subject's box over the frames he is visible + margin, fixed for the scene (a box that is too narrow leaves a hard seam: try 1 lost him at frame 300 when he ran out of the box, a vertical line half red / half dark).
2. Enlarge (Lanczos, 3-4x), 24 fps, no audio, as a crop clip.
3. The normal masked swap on the crop clip (same cast, prompt, seed; SAM finds the person easily at that size). 150-185 s for 24-27 frames.
4. Shrink the render back (INTER_AREA). Paste into the original frame ONLY where the render differs from the enlarged crop (|diff| > 22, opened, dilated 9 px, blurred 6 px = a soft mask), so everything the swap copied unchanged stays the original pixels.
5. Frames the subject is not in are not pasted (the crop clip can be just the frames he is visible).

## To build in the app
- **Per-scene option "Render people larger (crop and enlarge)"**: crop box from the mask check (it already tracks each person on every frame), zoom chosen so the subject is ~120-140 px tall (cap 4x), the swap pass runs on the crop clip through the normal job queue, the paste-back is part of the pass's output (so assembly, history, compare and "Show masks" work unchanged).
- **Suggest it automatically**: the mask check warns "X is only N px tall: render larger" when a person is under ~100 px.
- **Keep the crop at the scene's aspect or a multiple of 32** (the Relay graph's working size), and follow a moving subject with a per-frame crop centre if the union box would be most of the frame.
- **Tracking:** use the existing manual SAM 2.1 track (`track`) when SAM text cannot find the person on frame 0.
- **Higher-resolution finish (the real face gain):** the paste shrinks the crop back, which throws the extra detail away again. Keep it by compositing at 2x into a 2x upscaled copy of the scene when the deliverable is 1080p+ (pier film: 736x1344 -> 1080x1920).

## Known weak spots
- Fast motion blur (frame 300: a smear running out of frame): the top half swapped, the legs stayed dark.
- A faint pale smudge where the figure left the frame (frame 302).
- Light: scene 5 was a backlit silhouette and it still worked at this zoom; direct renders did not.

## Related, untried: Tessera "hero tiles" (ComfyUI-Tessera, installed)
`hero_min`, `model_hero`, `hero_sigmas` give face/subject windows (SAM3 mask) their own model and a hotter schedule inside the tiled refine = the same crop-and-enlarge idea for REFINING faces of people already swapped. One hero at a time (multiple heroes are on its roadmap). Not tried; see the test notes in AGENTS.md when done.
