# Ali B-side hardening 241-case catalog update

Date: 2026-12-07 (Asia/Shanghai)

This is affected-case evidence for the four cases added to the runnable catalog.
It is not a claim that all 241 real cases were rerun on one revision. The source
revision is `86b1a669b67aba0b374f9aae80376d77f7993a1b`; the final ingress-zone-only
revision is `d34da7b15235207e9c7154e5d81e04624e1af69d`.

| Case | Result | Duration | Evidence |
| --- | --- | ---: | --- |
| EVO19 | success | 49.258s | API instance 0 was SIGKILLed, instance 1 served health, the replacement PID changed, global admission shares summed exactly to their configured totals, and the real Ali Turn completed. |
| EVO20 | success | 10.373s | Seven task reads during a real Redis network fault all returned 503; Core projection generation was unchanged and no dirty row was written. The iptables fault rule was removed. |
| EVO21 | success | 0.208s | 100,000 Redis ZSET members produced exact ranks; sampled p95 was 0.188ms and PostgreSQL queue-count queries were zero. |
| EVO22 | success | 15.842s | An aged successful task was selected by retention and removed through the durable cross-domain lifecycle operation. |

Release identities:

- API: `a8a641b37a84e545efd58c5cb22c3b86a89dbb7a68de46a5f5cb47b2b29fc8d7`
- TaskClient: `0f58261d0e9c6bc7acc6f0cbb87006d2ca3c793ddb285c76591e2ef81943b44e`
- PlatformWorker: `0c840164e09e6630d7a24ec292364a4f44e057db7d17ee98a76c7fed38ee2a20`
- TaskProjector: `cb1ee8b14e899a972083a856434639e30c1a3790c32493b53b66a03f14f6917c`

Additional gates:

- Python: 1914 passed, 27 skipped.
- Frontend: 59 passed; production build succeeded.
- Deployment/ingress/module gates: 27 passed before deployment; the final
  shared-upstream-zone test passed 5/5.
- Browser task-mode flow passed with no page errors.
- Both API and both TaskClient ports were healthy after rollout. Existing three
  user-confirmation Turns retained their IDs and `WAITING_USER` state across the
  all-service SIGKILL rollout; no execution was replayed.
- PostgreSQL reported 60 application connections against `max_connections=100`.
- A 64-request ingress sample reached both TaskClient instances (28 and 36).
