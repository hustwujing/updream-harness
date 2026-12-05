# Task Client Module Rules

- This is a real example B-side application. It may use only the signed public task API.
- The appkey remains server-side and is never rendered, logged or returned to the browser.
- Do not import Ali repositories, database models, Redis clients or internal Session routes.
- Every business call supplies the authenticated external user ID and a fresh nonce.
- The page polls the client service; Ali SSE and Webhook are intentionally unsupported.
