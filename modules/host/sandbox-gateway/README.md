# Sandbox Gateway

Host capability gateway used by sandbox Runtime processes. It validates scoped
capabilities, routes model/provider traffic, serves the public proxy and ingests telemetry.

The public proxy validates every DNS answer against the frozen Turn policy,
then races the validated IPv6/IPv4 candidates with a bounded stagger inside one
configured connect timeout. Logs retain only safe family/count/errno dimensions.

The Gateway also serves immutable frozen Project File bytes to ProjectFS under
the existing Turn-scoped capability. It validates `(thread, turn, file)` in Core,
returns only size/SHA-256/version receipts and never exposes an object-store
reference or credential.

Synchronous Runtime commands that cross from Core to Media or Sites use the
shared exact-delivery primitive. A request returns success only after its own
durable `command_id` is acknowledged; delivering another command from the same
ordered stream is never treated as completion.

- Entry: `sandbox_harness.services.sandbox_gateway.gateway:run`
- Databases: core, media and sites through `GatewayRepositories`
- Units: `sandbox-gateway-aliyun` or `sandbox-gateway-opensandbox`
- Verification: gateway/security/proxy/model ingress tests and real capability probes

Model generation requests publish only request identity and cumulative public
output character count to bounded `model-turn` or `model-job` Redis streams at
the configured live interval. No prompt, response text or hidden reasoning is
included, and publication failure never delays or fails the Provider response.
