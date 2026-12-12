# Open Folder Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An "Open folder" button beside the assembled swap video and a video project's joined film.

**Architecture:** One backend helper opens File Explorer with a file selected; two POST routes look the path up from an id.

**Tech Stack:** FastAPI, React + TypeScript, TanStack Query, sonner.

**Spec:** `docs/superpowers/specs/2026-12-03-open-folder-design.md`

## Global Constraints

- The page sends only the project / video id, never a path.
- The button shows only when the film exists; both routes answer 404 `no assembled video yet` otherwise.
- The folder opens on the PC running the backend (Windows).
- No commits: the user has other uncommitted work and has not asked for one.
- Tests run as `E:\repo\wan2.1gp\.venv\Scripts\python.exe -m backend.tests.<name>` from the repo root, and never open a real window.

## Review Focus

- The film path is stored but the file was deleted: 404, no Explorer window.
- A path with spaces and accents (`Imágenes`): the file is still selected.
- Unknown id: 404.
- `explorer.exe` exits with code 1 even on success: not reported as an error.
- A relative or forward-slash stored path: normalised to an absolute Windows path.

---

### Task 1: Backend helper and routes

**Files:**
- Create: `backend/reveal.py`, `backend/tests/test_reveal.py`
- Modify: `backend/swap/api.py` (new route beside `/swaps/{project_id}/assemble`), `backend/main.py` (beside `/videos/{video_id}/concat`)

**Interfaces:**
- Produces: `reveal.show_in_folder(path: str | None) -> None`, raises `FileNotFoundError` when `path` is empty or not a file.
- Produces: `POST /swaps/{project_id}/open-folder` and `POST /videos/{video_id}/open-folder`, both `{"ok": true}`.

- [ ] **Step 1: Write the failing tests** in `test_reveal.py` (same `__main__` runner block as `test_swap_api.py`). Replace `reveal.subprocess.Popen` with a recorder.

```python
def test_selects_the_file_even_with_spaces_and_accents():
    # file at <tmp>/Im\u00e1genes nuevas/final video.mp4, passed with forward slashes
    reveal.show_in_folder(f.as_posix())
    assert calls == [f'explorer /select,"{f.resolve()}"']

def test_missing_or_empty_path_opens_nothing():
    for bad in (None, "", str(tmp / "gone.mp4")):
        with pytest_raises(FileNotFoundError): reveal.show_in_folder(bad)   # a local try/except, no pytest here
    assert calls == []

def test_swap_route():
    # unknown id -> 404; project without a final -> 404 "no assembled video yet", no call;
    # final.path set to a real file and status "done" -> 200 {"ok": True}, one call naming that file
```

- [ ] **Step 2:** Run `... -m backend.tests.test_reveal`. Expected: FAIL (no module `backend.reveal`).
- [ ] **Step 3:** Implement `show_in_folder`: `subprocess.Popen(f'explorer /select,"{Path(path).resolve()}"')` (one command string: Explorer misparses a quoted argument list), return code ignored.
- [ ] **Step 4:** Add the swap route (`_get(project_id)["final"].get("path")`) and the video route (`concat_output_path` of the video; `store.NotFound` -> 404 `video not found`). `FileNotFoundError` -> `HTTPException(404, "no assembled video yet")`.
- [ ] **Step 5:** Run `test_reveal` and `test_swap_api`. Expected: all pass.

### Task 2: Buttons

**Files:**
- Modify: `frontend/src/lib/swapApi.ts`, `frontend/src/lib/api.ts`, `frontend/src/pages/SwapDetail.tsx` (beside the Download link under the final video), `frontend/src/pages/VideoDetail.tsx` ("Full Video Preview" header, beside "Re-join clips")

**Interfaces:**
- Consumes: the two routes from Task 1.
- Produces: `swapApi.openFolder(id: string)`, `api.openVideoFolder(videoId: string)`.

- [ ] **Step 1:** Add both API calls (POST, no body).
- [ ] **Step 2:** Add an "Open folder" button on each page, shown only when `project.final_url` / `video.concat_output_url` is set; on error `toast.error(message)`.
- [ ] **Step 3:** Run `npm run typecheck` in `frontend/`. Expected: no errors.
- [ ] **Step 4:** Restart the backend (queue idle; `WANGP_ROOT=E:\repo\wan2gp-v17`), click both buttons in Chrome, and confirm Explorer opens with the file selected.
