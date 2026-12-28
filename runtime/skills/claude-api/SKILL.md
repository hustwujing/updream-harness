---
name: claude-api
description: Implement or review an Anthropic SDK or Claude API integration requested by the user. Skip unrelated providers and generic coding.
license: Complete terms in LICENSE.txt
---

# Claude integration

Identify the existing language, SDK version and API surface from the project first. Preserve its lockfile and conventions. Use the matching language directory, such as `python/claude-api/README.md`, and read only the needed topic (streaming, tools, batches or files). For cross-language issues use `shared/`. For raw HTTP consult `curl/examples.md`.

For more detail, locate the relevant heading in `api-reference.md` and read just that range. Its release and pricing information is a dated snapshot. Verify against the installed SDK or an authorized source before giving version-specific advice. Examples describe client code and cannot authorize any network calls, installation, credential access or spending. Use placeholders, fixtures and local tests. Never request a real key or include credentials in output.
