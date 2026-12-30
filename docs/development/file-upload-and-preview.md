# File Upload and Preview

## Scope

This guide applies to Composer attachments, Artifact and ProjectFile cards,
inline previews and document conversion. The source entries are
`web/src/main.jsx`, `web/src/DocumentPreview.jsx`,
`src/sandbox_harness/services/api/app.py` and `src/sandbox_harness/services/api/document_preview.py`.

## Contracts

- File picker and clipboard paste both call the owner-scoped `/api/uploads`
  API. A Turn references only the returned immutable Attachment record.
  Chat and task mode assign unique names before upload. Compare using NFC,
  preserve the first name and add numbered suffixes before the extension for
  collisions. Reserve names from the current draft and any in-flight submission
  that could be restored. Display and retry the exact assigned name. Never
  mutate an upload receipt or relax server-side duplicate path validation.
  Existing chat drafts may carry same-name upload receipts. At the browser
  API boundary, assign distinct local names on copies for both new Turns and
  appended inputs, preserving order, object references, sizes, digests and MIME.
  Verify ownership for every object. Keep the strict domain path validator
  and signed task role mapping unchanged. Test retry with the original receipts
  and a forged digest in `tests/test_user_isolation.py`.
- For browser, signed task and direct project uploads, use the bounded ISO
  file type box to recognize HEIC, HEIF and AVIF even under a JPEG filename.
  Keep the original filename, bytes and digest. An image brand is a type hint,
  never proof of successful decoding or permission to render inline.
  Artifact validation must still reject a mismatched declared type.
- For nonempty files, `web/src/transfer.js` requests owner-scoped reuse with
  `reuse=1` on upload preparation. A match requires a second empty completion
  request with the same flag. Recheck ownership there, including visibility
  of any source project upload, verify current object size, and read at most
  4096 bytes for image type detection. Never authorize from a digest alone.
  On a miss, small files use the body route and larger files retain multipart
  resume. Keep the reuse indicator out of immutable attachment receipts.
- Browser uploads expose per-file sent/total bytes and percentage through the
  upload transport. After Turn creation, Host-to-Runtime attachment transfer
  uses the durable `materializing_input` phase with bounded aggregate byte
  updates, so the UI distinguishes browser upload from sandbox preparation.
  Progress reporting is capped per Turn and does not add polling or one
  PostgreSQL write per network chunk.
- Chat uses [the message attachment route](../api.md#uploads-artifacts-and-project-files)
  for persisted user messages. Look up the exact message and original attachment
  position under the current owner. Validate the upload receipt and thread
  visibility before returning bytes. Never reconstruct an attachment from the
  latest file of the same name. Keep the position stable across gallery grouping.
  Uploaded HTML opens as text and uploaded Skill archives have no install action.
  The initial view shows up to eight files per message. Expanding the remaining
  cards must not submit the draft or create a new upload.
- Preview detection uses both MIME and filename extension. Download remains
  available for every format and is the fallback after a preview error.
- Image, video, PDF, PPT/PPTX, DOCX and XLS/XLSX artifacts use the thumbnail
  grid. Project files stay compact in the Workspace inspector.
- PDF uses PDF.js continuous pages. PPT/PPTX is content-hash cached after
  Host LibreOffice Impress converts it to PDF. DOCX and spreadsheets are
  parsed in lazy browser chunks; spreadsheet values render as React text,
  never injected HTML.
- SVG is served as `image/svg+xml` only under `Content-Security-Policy:
  sandbox; default-src 'none'` so image rendering works without script or
  external-resource execution.
- GLB uses a lazy Three.js viewer whose chunk is prefetched while the browser is
  idle. The modal reports viewer initialization, byte download, parsing and
  scene preparation separately. Browsers without WebGL get an actionable
  download fallback instead of a blank canvas.
- A successful Artifact whose basename is `index.html` represents a static
  interactive site. Its card uses the site treatment and opens the immutable
  sibling Artifact directory through `/api/artifacts/{id}/site-preview/` in an
  iframe sandbox without `allow-same-origin`. Never fetch it into a text `<pre>`
  and never render generated HTML in the main document origin.
- Artifact and ProjectFile responses stream from object storage, support one
  HTTP byte range, and use an owner-scoped immutable ETag cache. Do not buffer a
  complete large video or GLB in API memory before sending the first byte.

## Host dependency

The API Host needs `/usr/bin/libreoffice` and
`/etc/libreoffice/registry/impress.xcd`. On Ubuntu install
`libreoffice-impress-nogui`. Verify the selected API service account can execute
it before selecting a release; `tests/test_document_preview.py` verifies the
conversion and project-owned cache contract.

## Completion checks

After building, run [the message API tests](../../tests/test_message_attachments.py)
and `PYTHONPATH=src .venv/bin/python tests/run_browser_approval_race.py`.
The isolated [sent files journey](../../tests/browser_sent_files.cjs) uses real
local HTTP and file storage with model scheduling disabled. Check desktop and
phone grids, reload, same-name uploads, download and pending appends.

Run the frontend production build, `tests/test_document_preview.py`,
`tests/browser_document_previews.cjs` and `tests/browser_media_gallery.cjs`.
The browser cases cover pasted files, document thumbnails, PPT paging, PDF and
DOCX scrolling, spreadsheet sheet switching, SVG rendering and page errors.
Run `tests/browser_model3d_preview.cjs` for GLB prefetch, loading/rendering and
the no-WebGL fallback, plus object-store and owner tests for Range and ETag
behavior.
Run `tests/browser_site_deployment.cjs` and `tests/test_site_deployment.py` when
HTML detection, directory resolution, iframe isolation or deployment cards
change.
