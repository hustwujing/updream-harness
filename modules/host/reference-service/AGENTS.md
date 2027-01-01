# Reference service

Read the reference-service design, code and case specs before changing this module.
Own only the Reference database, private object namespace and authorized imports.
Never open another service database or return source configuration, raw descriptors,
credentials, prompts, file contents or private upstream URLs in diagnostics.
The import inspector is read-only. It must finish verification before publishing
anything, bound archive sizes and reject ambiguous or conflicting identities.
Run package, catalog, isolated PostgreSQL and caller contract tests for touched
paths. Distinguish offline verification from live upstream and deployment evidence.

## Product boundary

Implement independently from the published data and transport contracts.
Do not import or translate another project's code, prompts, rules, runtime
bundles, credentials or deployment scripts. Keep format-specific fields inside
the import adapter. Catalog records describe facts and available resources.
No prompt matching, mandatory shot sequences, casting rules or approval flows.
Creative decisions belong to the selected Harness with optional Skill guidance.
Reuse Vela ownership, Capability, signed requests, replay protection, Job
lifecycle, budget, object storage, Project Files and Artifact publication.
A new table must have a catalog responsibility absent from those mechanisms.
