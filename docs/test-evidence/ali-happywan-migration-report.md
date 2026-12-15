# HappyWan migration evidence

Date: 2026-12-15

## Scope

The Alibaba video catalog exposes only `happywan` through the
`happywan_video` Adapter. The prior Alibaba edit-only contracts, Worker branches,
catalog entries and current real-case definitions were removed. PostgreSQL was
checked before removal and contained no nonterminal Jobs for either retired
Adapter.

The public contract follows the Alibaba Model Studio
[HappyWan API reference](https://help.aliyun.com/zh/model-studio/happywan-video-generation-api-reference):

- text, first-frame, last-frame, first/last-frame, multimodal reference, edit
  and extend modes;
- 480P, 720P and 1080P; `adaptive`, 21:9, 16:9, 4:3, 1:1, 3:4 and 9:16;
- integer duration 2-45 or `-1` smart duration;
- at most 50 images, 10 videos, 10 audio files and 70 references in total;
- MP4/MOV output, generated-audio and watermark controls;
- documented image, video, audio, codec, frame-rate, dimension, size and
  aggregate-duration boundaries.

## Direct real Provider probes

All probes used the configured production HappyWan route. Success required a
downloaded, `ffprobe`-readable result; task acceptance alone did not pass.

| Mode | Parameters exercised | Result |
| --- | --- | --- |
| edit | `duration=-1`, adaptive, audio | 8.875s, 896×456, H.264/AAC, 24fps |
| first/last frame | 2s, 480P, adaptive, MOV, no audio | 2.042s, 698×586, ProRes MOV, no audio |
| multimodal reference | image + video + audio, 2s, 480P, 1:1 | 2.042s, 640×640, H.264/AAC |
| extend | forward, 2s, 480P, adaptive, audio | 2.042s, 896×456, H.264/AAC |

The edit task took 1,187 seconds. The other three tasks completed in 197-288
seconds. This is Provider execution evidence, not a latency guarantee.

## Automated coverage

- Provider contract tests cover every mode and exact accepted/rejected parameter
  and reference boundary.
- Worker tests cover request normalization, reference-role ordering, persisted
  accepted IDs, recovery polling, uncertain submission, invalid responses,
  output filename normalization and terminal reconciliation.
- K09 uses HappyWan for the Alibaba representative edit slot; K10 includes all
  seven modes in the exact cross-Provider capability matrix.
- K16 is a seven-Job, one-confirmation real matrix containing every HappyWan
  mode and immutable image/video/audio references.

The release gate retained 1,975 unaffected passes from the full Python run and
then reran every affected failure after repairing the exact capability matrix,
Runtime Code Bundle file list and current 248-case catalog accounting. The 11
affected Runtime Bundle and catalog tests passed. Focused Provider/catalog,
Worker, module ownership and reference tests also passed, and the frontend
production build completed successfully.
