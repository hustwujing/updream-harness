# GPU Scheduler Module Rules

- Keep GPU inventory and reservations independent from Core, Media and Sites databases.
- Bind only to loopback and require the configured bearer credential.
- Use GPU UUID as authority; device indices are informational launch hints.
- Reservation creation is idempotent by owner/job/generation and policy digest.
- Never release or overwrite a reservation through a stale node generation.
- Do not execute model or business code in this service.
- Complete with concurrent-client, restart, lease expiry and real GPU evidence.
