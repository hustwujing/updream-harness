# Changing Public Network Policy

## Applies to

Required for proxy allow/deny rules, destination resolution, allowed ports,
browser proxy behavior or sandbox firewall access.

## Current policy path

Runtime configures authenticated `HTTP_PROXY`/`HTTPS_PROXY` values using the
current Turn capability. Runtime supplies the signed token in the Basic username
and a fixed non-secret `turn` password so Python urllib sends the header.
Existing sandboxes may still send the empty password. Both forms must pass
the same signature, expiry, revocation and policy checks. Deploy Gateway
support before activating the new Runtime Code Bundle. Test urllib HTTP and
HTTPS CONNECT, request libraries and browser proxy forwarding. Requests and
the supported browser helper enter the configured Gateway proxy port. Host firewall rules allow the internal sandbox network to
reach only the Gateway/Runtime ranges and drop other traffic.

Gateway normalizes the requested host, resolves it itself, rejects the request
if any answer is non-public, then evaluates the Turn's frozen network access:

1. exact/wildcard domain deny;
2. resolved IP/CIDR deny;
3. for `restricted`, require an exact/wildcard domain allow or all resolved
   addresses allowed by IP/CIDR when the allowlist is non-empty;
4. for `public`, skip the allowlist;
5. preserve up to 16 validated numeric candidates in resolver order, interleave
   IPv6 and IPv4, and start bounded connection attempts 250 ms apart; the first
   successful connection wins within the configured total connect timeout.

Deny takes precedence. `*.example.com` does not match the apex `example.com`;
configure both when both are intended. `*` matches all destinations. Only ports
80 and 443 are supported. HTTPS paths are not visible.

## Safety requirements

- Normalize case, trailing dot, IDNA and IP spelling before matching.
- Reject schemes, credentials, paths and malformed wildcard/IP rules at startup.
- Check every DNS answer to prevent mixed public/private resolution bypass.
- Never use multi-address fallback to bypass policy: validate every DNS answer
  before any candidate connection starts.
- Apply CIDR deny even when the domain is allowed.
- Recheck redirects and browser subresources as separate proxy requests.
- Direct IP requests must not bypass IP/CIDR policy.
- Blocked requests return `destination_denied`; invalid/private destinations
  retain `destination_rejected`.
- Do not log the requested full URL or capability token.
- Connection telemetry may contain candidate/attempt counts, address families
  and numeric errno only. It must not contain destination names or addresses.

## Configuration and rollout

Lists are JSON environment values:

```dotenv
SANDBOX_HARNESS_PUBLIC_PROXY_ALLOWLIST='["example.com","*.example.com"]'
SANDBOX_HARNESS_PUBLIC_PROXY_DENYLIST='["blocked.example.com","203.0.113.0/24"]'
```

Validate configuration before restart, confirm no active model/public streams
will be interrupted, restart Gateway only, inspect `/health` policy counts and
test an authenticated-account public destination plus an anonymous restricted
rejection with short-lived capabilities.

Run `test_public_proxy.py`, `test_gateway.py`, `test_config.py`, capability tests
and the Runtime/browser proxy contract tests.
