# Ali Preview Protocol 227-Case Report

## Result

The composite report
`.data/evidence/real-campaign/all-227-preview-b2cf156.json` contains 227 unique
cases: 227 successes, zero program failures and zero non-program failures.
Unaffected cases retain their tested revisions; the report is
`composite_verified`.

## Incident

Thread `a2a06f40d30640f798a934fa8b43753b` exposed four related failures. The
Harness started an HTTP preview as an ordinary one-hour task, never created an
owner port grant, could not perform a successful service stop, and held a later
user input until the task timed out. Initial screenshot attempts also ran before
the preview path was ready, while directory delivery used the file-only API.
The final static site and screenshot were valid, but both Turns ended with
`background_job_failed`.

## Resolution

- `sandbox-preview start` declares a service, freezes its preview port, requires
  a `0.0.0.0`/`::` listener and waits for local HTTP 2xx/3xx readiness.
- The browser creates the usable URL only through the existing owner-scoped
  port grant. It shows open/stop controls in the main conversation area rather
  than requiring Sandbox Inspector navigation.
- `sandbox-preview stop` uses the supervisor-confirmed service stop path.
- If an ordinary task is still listening when Harness execution ends, Runtime
  cancels it immediately and returns `background_service_misclassified` rather
  than waiting for its deadline.
- Known legacy development-server commands are rejected during their start
  call, return a replacement target and never return a usable localhost URL.
  Other background tasks keep their existing start path; a short-lived custom
  listener is explicitly covered and may complete normally.
- Runtime guidance forbids invented localhost, wildcard or provider endpoint
  URLs and routes directory sites through the site publication contract.

Authoritative code:

- `src/sandbox_runtime/preview_cli.py`
- `src/sandbox_runtime/app.py`
- `src/sandbox_runtime/instructions.py`
- `src/sandbox_harness/common/contracts/errors.py`
- `web/src/main.jsx`

## Verification

- Full Python gate: 1765 passed, 23 skipped, zero failed in 422.71 seconds.
- Focused Runtime/Host: 144 passed; final Inspector/API slice: 58 passed.
- Frontend: 52/52; production build passed.
- Playwright: owner URL creation and out-of-band stop passed at 390x844 and
  1280x900 with zero page errors.
- `PV01`: real Ali preview returned HTTP 200, stopped normally and completed in
  36.331 seconds.
- `PV02`: a real misclassified listener was cancelled and returned the expected
  error in 18.856 seconds; its failed tool receipt and public transcript contain
  no internal localhost/wildcard URL; cleanup completed.
- `PV03`: the legacy command was rejected, its replacement preview returned
  HTML/200 through an owner grant, explicit stop resolved the parent failure,
  the Turn completed and no internal URL entered public text.
- Deployed mobile Playwright showed `准备 Runtime` instead of a long-lived zero
  counter, then observed the first response/public counts animate from zero.
- Prefixed-ingress Playwright verified that preview links remain below
  `/sandbox-harness-platform-parallel-ali/` rather than resolving to the domain
  root JSON API.

## Deployment

- Runtime Code Bundle:
  `75496141cb38126f26db74050ccfc671d8c6c3238c19a2ba1cffeab7f43ddb43`.
- Web distribution:
  `6186b862d3c35d40765555b6dadafa77fa7ed82f4bddb4e612e9a6106b05f7e6`.
- API: `497ebb758170b612fabe6b231f38eefc5c520eb12d9339335f3626e72400fa3e`.
- PlatformWorker:
  `52ea3d66045f3a2d9071c5c25a2eef96c61a48c9ac7b7759597cb3ce5d148e7a`.
- JobWorker:
  `9babf1e955da3365694847a4fa3e99e662de9410a695d0f71acd5a0439930242`.
