# Web UI

React browser application for conversations, confirmations, execution graph, files,
media/site progress, account settings and the sandbox inspector.

Task mode opens as a separate page with selectable complex fixtures, committed
progress polling, approvals, pause/resume/cancel controls and result downloads.
Its overview renders the projection's bounded task composition summary: media,
parallel/fixed work and site publication with factual counts and normalized
states. It does not infer dependencies or progress from elapsed time.

The progress tab keeps one Turn-scoped cumulative public-character
counter mounted across tool calls while visible. Harness round details animate content-free
character totals received from the API's live model-progress projection.

The top bar renders durable environment preparation phases: sandbox allocation,
Runtime configuration, checkpoint restore, and managed-file verification,
reuse, update, add and delete with bounded file/byte progress. It does not infer
these phases from elapsed time. Durable `state` SSE events update the matching
Turn immediately under a monotonic event-ID fence; background refresh merges
that overlay so a slower stale response cannot regress the visible phase.

- Build: `npm --prefix web run build`
- Artifact: `web/dist` with a configured distribution digest
- Verification: Vitest, production build and desktop/mobile Playwright checks

The active chat card times queueing from creation and execution from the
first scheduler admission (`admitted_at`). Missing admission data never
implies that execution started. The graph navigator searches the selected
component including folded children. It preserves backend dependencies,
uses a vertical layout on narrow canvases and reads from the existing graph
snapshot without a separate polling loop.

### 首页梵高专区

对话首页按会话的 `reference_catalog` 开关延迟加载 `VanGoghExamples`。任务页和关闭状态不加载专区。示例文本及输入清单在 `web/src/van-gogh-examples.json`，仅 `files` 进入当前草稿，`demo` 只供预览。切换或恢复时保留手动添加的文件。发送和后续确认沿用现有流程。

`web/src/example-assets/` 只放可公开分发的示例文件。图片、视频、海报与合成对白来自 Vela 创作样例。地球原图为 [NASA/JPL · PIA00123](https://science.nasa.gov/photojournal/earth-pacific-ocean/)，合成图与推近镜头为创作示意。开关控制入口与工具，不承担公开静态文件的访问鉴权。变更素材时同步核对 `files.json` 的大小与 SHA-256，跑 `browser_van_gogh_examples.cjs` 和 `browser_example_attachments.cjs`。
