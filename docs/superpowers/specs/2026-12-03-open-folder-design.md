# "Open folder" for assembled videos (approved 2026-12-03)

**Intent:** get at the finished file on this PC without hunting for its path.

**Goals:** a button beside the assembled swap video and beside a video project's joined film that opens File Explorer with that file selected.
**Non-goals:** copy-path button, opening other files or folders, opening anything on a remote device.
**Constraints:** the page sends only the project / video id, never a path. The button shows only when the film exists. The folder opens on the PC running the backend.

**Approaches:** (1) backend opens Explorer (picked: it is what was asked for); (2) "Copy path" button (works from any device, but you paste it yourself).

**Design:** `POST /swaps/{id}/open-folder` and `POST /videos/{id}/open-folder`, both through one helper; 404 when there is no film yet.
