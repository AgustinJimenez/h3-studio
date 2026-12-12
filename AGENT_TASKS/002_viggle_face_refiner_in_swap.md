# Viggle + Face Refiner + high resolution in the Swap page

**Status:** Done (2026-10-06), except a live long-chunk Viggle run (see Verified). Origin: the "Chavo dance" investigation (`docs/investigations/2026-10-06_replace_character_and_background.md`), which found that **Viggle-Animate then WanGP's H3 Face Refiner with the character's photo, at native ~1080 (1088x1312)** gives the best "replace the person in an existing video" result: exact motion, real background, his face. That was done by hand with scripts; this task puts it in the Swap page.

## What already exists (do not rebuild)

- `backend/swap/viggle.py` + `POST /swaps/{id}/passes/{pass_id}/viggle`: stills (Qwen edits of the scene's first frame, `make_stills`), then Viggle (`viggle_animate`, `IVU`). Only for a scene's first pass (`order == 0`).
- `backend/swap/upscale.py` + `POST /swaps/{id}/passes/{pass_id}/upscale` (`process_id`, `multiplier`) and `GET /swap-upscalers` (WanGP's catalog, includes `h3facerefine`). The result is added to the pass history, not put in use. **No UI calls it.**
- Viggle is in the current WanGP (added 2026-09-06); nothing here needs WanGP v17.

## Changes

1. **Face Refiner with the cast photo**: `upscale.start(..., reference_images=[...])` passes `spatial_upsampler_reference_images` (and one face) for `h3facerefine`; the upscale endpoint fills it with the pass's cast `image_path` by default (`use_cast_photo`).
2. **Viggle renders the whole chunk**: the control clip and `video_length` are the chunk's frames rounded up to the H3 grid (17n+5), at least 124; `sliding_window_size` stays 124 (Viggle's window). A `clip_path` given by the caller keeps its own length.
3. **Size**: the stills panel offers 1088 (short side), next to 320/480/640.
4. **UI**: on a finished result, "Refine face" (H3 Face Refiner, cast photo) and "Upscale x2" (FlashVSR) buttons; show `upscale_error`.
5. Tests: `test_swap_upscale.py`, `test_swap_viggle.py`, `test_swap_api.py`.

## Notes / gotchas from the investigation

- Face Refiner's private runtime hardcodes a GGUF Q4_K_M Qwen3-VL text encoder (one-time 14.6 GB download, already done on this PC). Refining ~38 s for 11 s at 640, ~6 min at 1088x1312.
- Viggle at 1088x1312 for 277 frames: ~17 min incl. load. Fine above H3's ~1 MP training size in the one test.
- Videos written by a different WanGP version can carry metadata that breaks post-processing (`'NoneType' object has no attribute 'get'`); `ffmpeg -map_metadata -1 -c copy` fixes it.
- Viggle cannot change the place (the driving video wins); for a new place use Ref2VA + depth with an environment image.

## Verified (2026-10-06)

- Backend tests: all 11 swap suites pass (131 tests), 5 new: face refiner gets/records the photos, upscale without photos, control-clip length on the grid, long chunk rendered whole, endpoint uses the cast photo unless `use_cast_photo: false`.
- Frontend: `tsc` passes; "Refine face" / "Upscale x2" show on every scene's result in use; the stills panel offers 1088p.
- Live: "Refine face" clicked on the Dance floor swap, scene 3 (Markos, Viggle result 704x1248) → H3 Face Refiner with `markos.png` from the cast, 103 s, added to the history as "Face refined"; face moved slightly toward the photo, rest unchanged.
- **Not live-tested yet**: a Viggle run on a chunk longer than 124 frames through the Swap page (covered only by the unit test). Swap chunks are <=124 frames in preview quality anyway; it matters for final-quality chunks (<=243).
