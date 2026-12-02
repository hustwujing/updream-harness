# Ali Preview Protocol 226-Case Report

## Result

The composite report
`.data/evidence/real-campaign/all-226-preview-46d2052.json` contains 226 unique
cases: 226 successes, zero program failures and zero non-program failures.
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
- Runtime guidance forbids invented localhost, wildcard or provider endpoint
  URLs and routes directory sites through the site publication contract.

Authoritative code:

- `src/sandbox_runtime/preview_cli.py`
- `src/sandbox_runtime/app.py`
- `src/sandbox_runtime/instructions.py`
- `src/sandbox_harness/common/contracts/errors.py`
- `web/src/main.jsx`

## Verification

- Full Python gate: 1761 passed, 23 skipped, zero failed in 367.24 seconds.
- Focused Runtime/Host: 148 passed.
- Frontend: 49/49; production build passed.
- Playwright: owner URL creation and out-of-band stop passed at 390x844 and
  1280x900 with zero page errors.
- `PV01`: real Ali preview returned HTTP 200, stopped normally and completed in
  34.056 seconds.
- `PV02`: a real misclassified listener was cancelled and returned the expected
  error in 18.572 seconds; cleanup completed.

## Deployment

- Runtime Code Bundle:
  `5ee9a6a6d903f7be9098b5b4dcc1c74304c86e69f4cf13c223c6f15277c6bc52`.
- Web distribution:
  `a60cef83412d5fe6b98aefe893d0a00ab841b8736da9f344f7e399d8cfadeff4`.
- API: `fe79237d900ff309a6885ad56c5053e0bf6549deee1c57455c3350fe95d783c2`.
- PlatformWorker:
  `52ea3d66045f3a2d9071c5c25a2eef96c61a48c9ac7b7759597cb3ce5d148e7a`.
- JobWorker:
  `9babf1e955da3365694847a4fa3e99e662de9410a695d0f71acd5a0439930242`.
