# Ali Storage Client Template Update Report

## Scope And Result

On 2026-11-30, every template in Ali Agent Sandbox region `cn-shanghai`, Team
`3464a337-0bd0-4874-846d-0bc3ef00859c`, was updated with
`buildConfig.installStorageClients=true`. All 22 templates use second-generation
MicroVM runtime and returned to `ready`; no update failed.

Ali documents that this option installs the JuiceFS Enterprise client, RADOS
runtime libraries and FUSE 2. It does not create a filesystem, mount a volume,
configure VPC access or grant storage credentials. This report therefore proves
template client readiness only; JuiceFS/BOSS remains unconfigured.

## Updated Templates

| Template ID | Name |
| --- | --- |
| `s0d76g5k0tjjrsohn7dm` | sandbox-harness-primary-deepseek-8b79ea54c753 |
| `s60365350cm4d3at61fw` | sandbox-harness-primary-claude-8b79ea54c753 |
| `k83a77nvvxacq0fcb1hp` | sandbox-harness-primary-codex-8b79ea54c753 |
| `fnq43pw4p4moij1j96ba` | updream-data-analysis-deepseek-2418b0012f43 |
| `eb5hd762ixjhcsige81l` | updream-data-analysis-claude-2418b0012f43 |
| `ob4hjibvwe4aozotat7u` | updream-data-analysis-codex-2418b0012f43 |
| `bhiaew8y5h14fgndpx5k` | updream-web-browser-deepseek-2418b0012f43 |
| `f4qcbtk46tha4p8re9r8` | updream-web-browser-claude-2418b0012f43 |
| `9o40eyom2w5s71kr0shx` | updream-web-browser-codex-2418b0012f43 |
| `pbsazl5y5z5p6j5saaqv` | updream-office-deepseek-2418b0012f43 |
| `y9h1lo3dfpnk23lcjzva` | updream-office-claude-2418b0012f43 |
| `je0a3k2obwfitw27gtj9` | updream-office-codex-2418b0012f43 |
| `a7qtkwi5wwdmyramvcdf` | updream-media-cpu-deepseek-2418b0012f43 |
| `hnuv71hh17tfz17mftgh` | updream-media-cpu-claude-2418b0012f43 |
| `m9i7rdvqh9dg3h28hxf7` | updream-media-cpu-codex-2418b0012f43 |
| `mnr9c8kiytcstbsfkewk` | updream-general-cpu-deepseek-2418b0012f43 |
| `kqm7hituarjzmqcbtjg8` | updream-general-cpu-claude-2418b0012f43 |
| `iks0qo577kvgiefggjj3` | updream-general-cpu-codex-2418b0012f43 |
| `yu5dqsvox4voo1mgcmni` | updream-primary-full-cpu-deepseek-2418b0012f43 |
| `5cuokbzvv6v1mkeq213k` | updream-primary-full-cpu-claude-2418b0012f43 |
| `zu5vy269mmlpga8vro7b` | updream-primary-full-cpu-codex-2418b0012f43 |
| `1unb16u46k1y13s0dppg` | code-interpreter-v1-f8px |

## Verification

- The linked Claude template was updated first as a canary, reached `ready`,
  created a real sandbox with healthy Bootstrap in 2.120 seconds and was
  deleted with confirmed absence.
- The current Codex and DeepSeek Primary templates subsequently created healthy
  real sandboxes in 2.757 and 2.192 seconds. Both were deleted; no test
  allocation remained.
- The remaining templates were updated in bounded batches of four. Every
  UpdateTemplate request was individually accepted and every final status was
  `ready`.
- Existing sandboxes retain the client version from their creation; newly
  created sandboxes use the rebuilt template.

References:

- [Ali custom template storage clients](https://help.aliyun.com/zh/agent-sandbox/build-and-manage-custom-templates-with-code)
- [Ali dynamic JuiceFS mount](https://help.aliyun.com/zh/agent-sandbox/mount-juicefs-dynamically)
