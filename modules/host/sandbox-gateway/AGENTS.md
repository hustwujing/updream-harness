# Sandbox Gateway Module Rules

- Keep all authorization Turn-scoped; never accept browser identity as capability proof.
- Never log prompts, bodies, credentials, arbitrary headers or raw upstream errors.
- Live model progress may expose only request identity and cumulative response/public
  character counts; never expose the reasoning or tool-argument strings being counted.
- Provider failure must not fall back to host execution.
- Use the repository allowlist; add cross-domain work through durable commands.
- Preserve bounded request, token, proxy and telemetry limits.
- Public proxy resolution must validate every DNS answer before connecting.
  Preserve the validated candidate set and use bounded staggered IPv6/IPv4
  fallback; never log destination names, addresses or raw socket errors.
- Complete with gateway/security tests and both provider route checks.
