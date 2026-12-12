# Investigation: put a character into an existing dance video (and change its place)

Started 2026-10-05/06 on the "Chavo dance" clip. Status: living-room batch **done** (2026-10-06); Face Refiner test **done** (see "Viggle + Face Refiner" below).

## Viggle + Face Refiner (keep the character's face)

Viggle takes exactly one image (WanGP rejects a second: "Only one Image Reference… is supported"), so the profile photo cannot go into Viggle itself. Second pass instead: WanGP's **H3 Face Refiner** (`spatial_upsampling="h3facerefine"`, `spatial_upsampler_reference_images=[photo]`, `spatial_upsampler_param=1` face) on the Viggle street take trimmed to 11 s, on the current (pre-v17) WanGP via `shared.api` (`scratchpad/viggle/run_face_refine.py`).
- Result: the face moves visibly toward the photo (fuller face, the photo's beard line, clearer eyes) in frontal and head-down frames; little change in side profiles. Body, motion and background untouched; no flicker seen. Defaults used (0.45 denoise, 0.75 strength, 4 steps); stronger settings not tried yet.
- Time: refining ~38 s for the whole 11 s clip (one window); the first run took 44 min because of the one-time 14.6 GB GGUF text-encoder download.
- Output: `scratchpad/viggle/face_out/viggle_chavo_11s_post.mp4`.
- Pipeline that works: **Viggle (motion, body, background) → Face Refiner with the profile photo (face)**. Also: repaint a frame where the face is large and frontal to give Viggle more facial detail.

### Higher resolution (2026-10-06)
- **Native 1080: Viggle at 1088x1312** (control clip rebuilt from the source at 1088x1312, repainted frame scaled up from 928x1120) then Face Refiner: Viggle 1014 s incl. load, Face Refiner 353 s. Clearly the best: much sharper face (eyes, beard edge, ear) and closer likeness than 640; no degradation above H3's ~1 MP training size in this clip. `Downloads/chavo_dance_results/street/viggle_1080_11s_face_refined.mp4`.
- **FlashVSR x2 of the 640 face-refined take** (1280x1536): 151 s, `.../viggle_640_face_refined_flashvsr_x2.mp4`. Keeps the exact take but cannot add facial detail.
- **Gotcha: WanGP post-processing reads the settings embedded in the input video's metadata** (`wgp.py` `get_settings_from_file` in the edit_postprocessing path). FlashVSR on the Viggle files written by the v17 worktree failed instantly with `'NoneType' object has no attribute 'get'` on the pre-v17 WanGP; `ffmpeg -i in.mp4 -map_metadata -1 -c copy out.mp4` fixed it. The exact field that breaks it was not pinned down (correction: it is NOT an unknown model, the pre-v17 WanGP knows `viggle_animate`, see below). The main `wgp_config.json` `last_model_type` was also reset to `minimax_h3_ref2va_pruned` (backup in the scratchpad); not the cause.


## The task

- Source: `C:\Users\agus_\Downloads\dcULrDfsDc0_FNIY.mp4` (576x690, 30 fps, 16.9 s), first 11.5 s used. One handheld shot of a street dancer (kicks, hops, low footwork) on one downtown street; the camera slowly circles part of the way around him, so the background turns from a sky-blue wall to beige colonial buildings. People walk past behind him.
- Character: Achucarro, photo `C:\Users\agus_\OneDrive\Imágenes\personajes_tipy\achucarro2.png` (290x389). Qwen LoRA `esteban_achucarro_qwen21_e3` (trigger `esteban_achucarro`) in ComfyUI.
- Second goal: the same dance in a different place, Mapache's living room (`C:\Users\agus_\OneDrive\Imágenes\mapaches_house.png`).
- Common settings: 277 frames (11.5 s, on the 17n+5 grid), seed 4242. The depth / control clip is `backend/data/videos/chavo-dance-from-references-bbe9284e/controls/chavo_0-346_640x768_277f.mp4` (source frames 0-346, 640x768, 24 fps, RGB).

## Videos in h3-studio

- **Chavo dance (from references)** `bbe9284e...` (street). Current take `..._590e735c` = Ref2VA + depth on pre-v17 WanGP: the good street version.
- **Chavo dance - living room** `8a593e74...`: four clips (ref_low, depth_low, ref_high, depth_high) plus `experiments/` with the v17 outputs (`room_cnu_pose_{low,high}.mp4`, `room_viggle_{low,high}.mp4`).
- Disposable: **v17 smoke test (disposable)** `edbfc29c...`, can be deleted.

## Methods tried (street, same person replaced)

| Method | Where | Result |
|---|---|---|
| Ref2VA + depth (`IDV`), pre-v17 WanGP | h3-studio | **Good**: right street, tracks the original's moves, he stays in frame. 711 s at 640x768 (72 s/step, 8 steps PDD). |
| Ref2VA + depth on WanGP v17 | h3-studio | **Broken**: grey void / depth map leaking into the picture. v17 removed depth control from Ref2VA (see below). |
| Same with `H3_ALIGNED_CONTROL_VIDEO = True` patch on v17 | h3-studio | **Worse**: the output is the depth map itself. |
| FL2VA ControlNet-Union, depth (`DV`) + start frame, v17 | standalone script, v17 worktree | Works but looser: generic motion, a white stool from the start frame duplicated several times. 20 steps, 25 s/step at 640x768. Identity only from the start frame. |
| **Viggle-Animate** (original video + one repainted frame), v17 | standalone script, v17 worktree | **Best for replacing the person**: the real original footage around him, moves frame-exact, good likeness. 421 s total first run (only ~1.7 min of it denoising, 3 steps). Output `scratchpad/viggle/out/viggle_chavo_test(3).mp4` (285 frames: trim to 11 s). |

Prompt lessons from the street runs:
- "the camera swings… in one fast whip pan" made the camera leave him for ~3 s; the original only *looks* like a location change because the camera orbits him. Describe it as one street with the camera slowly circling him.
- "the street behind him changes in a quick blur" was not the cause of the grey void (that was v17), but describe what really happens anyway.

## Living room batch (same dance, new place)

Edited frame for pose/Viggle: Qwen edit with 3 sources (original frame 0 for pose/framing, his photo, the room), `characters/f827a4ca..._img_5c1b2a99....png` in the street video. The room came out faithfully.

| Method | Low 320x384 | High 640x768 |
|---|---|---|
| Ref2VA + movement reference (`IV-`, original clip as `<Video 1>` "dance movement only", room photo as environment) | **Good**: right room throughout, dances in front of the sofa, camera mostly steady. 248 s. | **Good**: right room; but the framing differs from the original (opens close on him, waist up, then pulls back). 837 s. |
| Ref2VA + depth (`IDV`) + room photo as environment | **Good**: right room despite the street's depth, moves closer to the original, camera turns a little. 223 s. | **Best**: right room, full-body framing and moves line up with the original frame by frame, camera turns slightly like the original. 726 s. |
| ControlNet-Union pose (`PV`) + edited start frame, v17 | **Poor**: drifts to another room (wooden floor, blank walls), mostly walking, ghosting. 758 s incl. CPU pose detection. | Right room this time, but mostly stepping/swaying, little of the real dance, static camera. 1152 s incl. CPU pose detection. |
| Viggle + edited frame (person + room), v17 | **Street comes back** (as its own card says: "where paint and video disagree, the video wins"). 117 s. | Street again, exact moves. 241 s. |

Files: h3-studio video `8a593e74...` clips (ref/depth, low/high) and its `experiments/room_{cnu_pose,viggle}_{low,high}.mp4`. Batch orchestration: `scratchpad/room/orchestrate.py` (h3 clips through the API, then the v17 tier as a subprocess, unloading the backend model in between); whole batch 1 h 15 min.

Conclusion: to change the **person only**, Viggle. To change the **place**, Ref2VA + depth with the new place as an environment reference image (movement reference is the fallback when the original's geometry would clash; pose ControlNet-Union and Viggle are not suitable for a place change).

## Correction: Viggle is NOT v17-only

Viggle-Animate was added to WanGP on 2026-09-06 (`057f9eca`, `defaults/viggle_animate.json`), before v17, so the version h3-studio runs already has it, and h3-studio's **Swap page already integrates it** (`backend/swap/viggle.py`: first-frame Qwen edit, then `viggle_animate` with `IVU`, 124-frame windows, tests in `test_swap_viggle.py`). The Viggle runs in this investigation used the v17 worktree only because that was assumed, not checked; they could have run on the current WanGP. ControlNet-Union is the part that really needs v17.

## WanGP v17 (2026-10-05) and why h3-studio is not on it

- v17 = MMGP v4: big VRAM savings, ~33% faster per H3 step here (46 vs 69 s/step, same clip). mmgp is now bundled in the repo (`mmgp/`), no longer from pip.
- **v17 removed "Transfer Depth Map From Control Video" (`DV`) from H3 Ref2VA** (commit `22c4fbf2`, 2026-09-29: "superseded by the FL2VA ControlNet-Union model"). h3-studio's depth clips (`IDV`) break on it. No GitHub issue about it (checked 2026-10-06; #2097 is the closest, motion transfer in general).
- State of `E:\repo\wan2.1gp`: `main` reset to tag `pre-v17-backup` (the working version) with the local `minimax_h3_main.py` fix re-applied, uncommitted. v17 is kept on branch `v17-merge`. `stash@{0}` is a duplicate of the local fix and can be dropped. Two locked v17 DLLs were left in `mmgp/allocator/` (harmless, no `__init__.py`; delete when unlocked).
- v17 worktree for experiments: `E:\repo\wan2gp-v17` (branch `v17-merge`). E: is exFAT (no junctions), so its `wgp_config.json` sets `checkpoints_paths` to the main `ckpts`. It downloaded the ControlNet-Union pruned module (4.2 GB) and Viggle-Animate pruned (21 GB) + its LoRA (1.3 GB) into the main `ckpts`.
- Middle ground if needed: `91301f0e` (2026-09-27), the last commit before DV was removed. 40 commits newer than now, `mmgp==3.8.2`, adds "Soundtrack Kept" with a depth control video (dance in sync with the source's own music), 3 video / 3 audio references, Qwen Image 2.1 edit fix. No speed boost (that came 10-02).
- Venv deps were checked against v17's `requirements.txt`: all pins match except platform-conditional lines; not the cause.

## Environment problems found

- **Pose detection runs on CPU**: `onnxruntime-gpu` (1.25 nightly, CUDA 13 build) cannot load its CUDA provider because `cublasLt64_13.dll` is missing (venv torch is cu126). DWPose falls back to CPU (~10 min for 277 frames). Same error appears in the h3-studio backend log. Fix: install the CUDA 13 cuBLAS runtime into the venv, or an onnxruntime-gpu CUDA 12 build.
- `backend/data/videos/mansion-haunting-5min-movie-import-5d81966b/config.json` is empty (0 bytes, 2026-08-31). Not from this work.
- `backend_server.log` is ~95% access log of the frontend's polling (`/model-status`, `/jobs/active`); the three `*_server*.log` files are tracked in git. To do: `--no-access-log` (or filter those routes) and untrack/gitignore the logs.

## Online check (2026-10-06)

- H3 character-swap LoRA: still only `akatz-ai/MiniMax-H3-Character-Swap-LoRA` (`h3_character_swap_pro4500_1000`, unchanged since 09-27; used by h3-studio's Swap page through ComfyUI). Other listings are re-uploads.
- **Viggle (official org)**:
  - `Viggle/Viggle-Animate`: 33B finetune of H3 Ref2VA, DMD-distilled to 3 passes. Official **ComfyUI nodes**: https://github.com/Saganaki22/ComfyUI-Viggle-Animate-H3 (so it can run without WanGP v17; h3-studio's Swap backend already mentions a Viggle method). Reference setup 480x832, 124 frames. Limitation: inherits the edit; where the edit and the video disagree, the video wins.
  - `Viggle/Qwen-Image-2.1-viggle-turbo` v0.3: 6-step distilled Qwen-Image 2.1 for edits with 1-3 references, ~5x faster than the 40-step base. Candidate for making the repainted frames.
  - `Viggle/Meridian`: re-camera on H3 (new camera path over an existing video or from one photo; orbit, dolly, freeze time).
- New H3 LoRAs this week are mostly styles and accelerators (anime, claymation, 360-orbit, turbo/8-step); nothing new for swapping.
- **DMAD** (https://github.com/Yzmblog/DMAD, ByteDance + Texas A&M, 2026-09-29, Apache-2.0): a new few-step distillation method (successor to DMD). Ships two 4-step rank-128 LoRAs (1.4 GB) for MiniMax-H3's **text-to-audio-video base transformer**, 1344x768, preferred 79% over DMD2 and 85% over rCM; `--low-vram` inference for 24 GB; training code included. **Not usable for our Ref2VA work as is** (their download excludes `Ref2VA/` and `FL2VA/`), not in WanGP. Worth watching: a DMAD Ref2VA student would likely beat PDD 8-step at 4 steps. Weights: https://huggingface.co/ZhengmingYu/DMAD.
- **H3 Face Refiner** (WanGP postprocessing `h3facerefine`, since 2026-08-24, so also in the pre-v17 version h3-studio runs): tracks up to 5 faces, re-denoises only the face crop with pruned Ref2VA (default 0.45 denoise, 4 steps, turbo) and pastes it back; takes **reference images** (`spatial_upsampler_reference_images`). Answer to "Viggle only takes one frame, not the profile photo": Viggle for motion/body/background, then Face Refiner with the photo. Test queued after the living-room batch. Note: its private runtime hardcodes a **GGUF Q4_K_M Qwen3-VL text encoder** (`TEXT_ENCODER_CONFIG = "gguf_q4_k_m"` in `postprocessing/h3_face_refiner/runtime.py`), a one-time 14.6 GB download on first use.

## Next steps (proposed)

1. Read the high-res batch results and pick the living-room method.
2. Trim the street Viggle take to 11 s and add audio (original or a song).
3. Decide how to bring Viggle into h3-studio: ComfyUI nodes (no WanGP change) vs a v17 backend.
4. Fix onnxruntime CUDA, quiet/untrack the server logs.
