# 需求追踪矩阵（F1~F24）

需求编号与优先级来自产品说明文档 §6。本表记录每条需求当前的落地情况。

## 图例

| 标记 | 含义 |
|---|---|
| ✅ | 服务端已完成，有测试覆盖 |
| 🟡 | 服务端部分完成，或仅服务端完成、客户端未做 |
| 🔜 | 需求已定，实现待做（本文档已写清口径） |
| ⛔ | 未开始 |
| 🚫 | 本期明确不做 |

> **当前整体状态**：服务端（`server/`）覆盖 F1、F4、F6、F7、F9、F10、F17、F20、F21
> 的后端部分。**网页端（`apps/web`）已跑通主链路**：项目列表（含最近学习）、资料上传
> （直传/分块续传）、加工任务（创建/轮询/取消/续跑/成本熔断展示）、**背诵舱（按句/按段粒度 + 三档模式 + 递进计时器）** + 手动改句、
> 图谱（预览确认 / 图谱视图 / 闪卡 / 掌握度）、打卡热力、设置（API Key/模型档案/导出）、
> 弱同步引擎 10 个单测。
> **Tauri 桌面端（`apps/desktop`）已出 exe 并实测启动**（见缺口 1）：页面与网页端**同源**
> （`src/main.tsx` import `@strayt/web/App`，vite alias 指到 `apps/web/src`），改网页端桌面端自动同步。
> 唯一遗留是 MSI/NSIS 安装包（`tauri build` 要从 GitHub 下 WiX 工具链，网络时断时续）。
>
> **背景**：初始迁移已经把图谱型的 `categories` / `nodes` / `edges` / `card_quotes` /
> `flashcards` 五张表建好，`plans` / `goals` / `checkins` 也有表和写入通道；
> 图谱服务端（抽取/合并/入库/接口）与网页端视图均已实现，**并已用真实 LLM 跑通
> 「文本 → 抽取 → 草稿 → 确认入库」端到端**（文本桥接路径，见缺口 2）。

## 测试分布（`server/tests/`，共 620 个测试）

> 数字取自 `uv run pytest --collect-only -q`，别手改 —— 改完跑一次刷新。

| 文件 | 用例 | 覆盖 |
|---|---|---|
| `test_align.py` | 47 | 通道 B 排版直配 |
| `test_align_llm.py` | 55 | 通道 A LLM 对齐 |
| `test_align_quality.py` | 32 | ⑦ 质量门控 |
| `test_api_jobs.py` | 26 | 任务 API、真实 RunManager 调度、孤儿任务回收 |
| `test_auth.py` | 41 | 口令认证四层（哈希/签名/过期/HTTP）+ CORS origin 精确性 |
| `test_category_rules.py` | 22 | F12 分类规则 CRUD、优先级语义、非法正则挡回 |
| `test_export.py` | 7 | 全量快照导出（口令哈希被剔除）+ 导入整库还原/拒绝覆盖/拒绝新版本 |
| `test_files.py` | 11 | 上传与文件管理（跨项目去重、删后重传复活、软删→恢复搬实体、图片上传标视觉通道） |
| `test_jobs.py` | 58 | 任务引擎、checkpoint、取消、续跑 |
| `test_llm.py` | 41 | 12 家 provider、牌价、自定义端点不可覆盖固定地址 |
| `test_pairs_edit.py` | 12 | F18 拆分/合并、`loc_page` 继承、`seq` 稠密唯一 |
| `test_parse.py` | 82 | ①~⑤ 解析管线 + 纯文本解析器（`.txt`/`.md`）+ 图片解析与 PDF 逐页光栅化 + 多栏表格视觉行还原 / 坐标字段（C-1～C-4） |
| `test_persist.py` | 21 | ⑧ 入库、拒收、人工微调保护 |
| `test_plans.py` | 9 | 计划读取聚合 + REST 建/改/删 |
| `test_projects.py` | 10 | 项目 CRUD、目标、模型档案、同名唯一、删项目连带搬文件 |
| `test_settings_api.py` | 22 | Provider 契约、自定义端点边界、模型档案视觉槽位校验、KV 不得改写口令哈希 |
| `test_sync.py` | 11 | 弱同步批量重放、冲突裁决、`pair_key` 寻址、带时区 `client_ts` |
| `test_maintenance.py` | 4 | 回收站清理：只清超期实体/软删行/会话，项目硬删前补搬孤儿实体（含「图谱项目带节点」的多路径外键回归） |
| `test_backup.py` | 2 | 备份轮转：只删超期目录，忽略 `.partial-` 与无关目录 |
| 图谱族（`test_graph_*.py`、`test_api_graph.py`、`test_api_mastery.py`、`test_api_flashcards.py`） | 101 | 抽取/合并/入库/掌握度/闪卡，含图片与扫描件 PDF 的视觉单元、建任务时的视觉模型预检与缺席原因 |

真实数据验证：
- `server/var_test/quality_e2e.py`（⑥⑦，12 篇 / 634 对）、`server/var_test/job_e2e.py`（③④⑤⑥⑦⑧ + 任务引擎，6 场景）—— 进程内跑引擎。
- `server/var_test/graph_image_e2e.py`（**图谱真实链路**，调真 LLM）—— 把 `地导导图` 思维导图经本地 OCR 合并成的
  `daotu.txt` 取前 N 节，走**纯文本解析器 + 图谱分节单元**，真跑一次 `GraphEngine` 抽取 → 预览确认入库，
  断言 nodes/categories/edges/引文都落表。用独立库 `strayt_test`，跑完清理（见缺口 2）。
- `scripts/smoke_http.py`（**协议面**）—— 对着跑着的服务端走客户端那条路：鉴权 → bootstrap →
  上传 → 建任务 → 轮询到 `success` → 校验篇目/对句/`loc_page` → F18 `pair_edit`（`pair_key` 寻址）
  → 旧 `client_ts` 重放判 `conflict` → F18 `split`/`merge`（行数守恒、`seq` 稠密唯一、`loc_page` 继承、
  不相邻拒绝合并）。加 `--graph` 额外跑 F12：分类规则 CRUD（整表覆盖 / 空白与非法正则挡回 / 可清空）
  与 `node_category` 写实体三道闸（未知 node、未知分类、非白名单字段）。需口令（`STRAYT_PASSWORD`，脚本自己走 `/auth/login` 换会话令牌）
  与在跑的服务端，跑完自动清理临时项目。单测抓不到、只能靠它抓的 bug 见 ADR-0007 / ADR-0008
  与缺口 3（本轮 `autoflush` 漏 flush）。

客户端单测：`packages/sync-engine/tests/engine.test.ts`（vitest，10 用例：入队持久化、
client_ts 偏移、按时间排序重放、LWW 冲突移除、error 保留、分页、断网保留、快照覆盖）。
门禁：`scripts/check-tokens.mjs`（`apps/` 与 `packages/ui` 禁样式字面量）+ 根 `npm run typecheck`。

---

## 6.1 接入与同步

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F1 | 服务端接入配置（地址 + 访问口令登录） | ✅ | **口令登录**（ADR-0009）：服务端 `app/core/security.py`（Argon2id 哈希 + HMAC 会话令牌）、`app/core/deps.py`（`require_session`）、`app/api/routers/auth.py`（`/auth/state` `/setup` `/login` `/password`）、`app/scripts/set_password.py`（忘记口令的 CLI 逃生口）；客户端 `apps/web` Setup 页**双态**（首次创建口令 / 之后输入口令，由 `/auth/state` 决定）+ 设置页「修改口令」+ `src/config.ts` 只存地址与会话令牌 | `test_auth.py`（33 例：哈希/签名/过期/HTTP 四层）；`scripts/smoke_http.py` 走 `/auth/login` 换令牌 |
| F2 | 弱同步：全量拉取 / 离线读 / 离线写队列 / 冲突按 `updated_at` 裁决 | ✅ | `GET /sync/bootstrap`、`POST /sync/batch`；客户端 `packages/sync-engine`（快照覆盖/写队列/flush 按 client_ts+LWW）+ `apps/web` store `save()`（直传优先、失败入队）。`client_ts` 在服务端统一折成 naive UTC（浏览器 `toISOString()` 带 `Z`，与库里的 naive 比较会 TypeError） | `test_sync.py`（11 用例）；`packages/sync-engine` `tests/engine.test.ts` 10 用例 |
| F3 | 同步状态角标 | ✅ | 客户端 `packages/ui` `SyncBadge`（synced/syncing/offline+待传数）+ `apps/web` Shell 顶栏 | — |

## 6.2 项目管理器

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F4 | 创建/删除/重命名项目，选类型 | ✅ | `app/api/routers/projects.py`；类型创建后不可改；项目名在活项目内唯一（软删后可重用同名，不加 DB 唯一索引）；删除把项目内资料一并搬进回收站，恢复时一并搬回 | `test_projects.py` |
| F5 | 项目列表：类型图标、最近学习、进度概览 | ✅ | `GET /projects` 概览字段；客户端 `apps/web` Projects 卡片：类型图标 `ProjectTypeTag`、篇目进度、**最近学习**（`dayjs` 相对时间，取已学篇目最新 `updated_at`）、创建日期；建项时可选背诵/图谱类型 | `test_projects.py`；web 冒烟已验 |

## 6.3 设置中心

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F6 | API Key 管理（12 家）+ 连通测试 | ✅ | `app/api/routers/settings.py` + `api_keys` 表（加 `base_url` 列）+ `app/llm/registry.py`（**注册表为唯一真源**，`Provider = Literal[tuple(PROVIDERS)]` 派生，见 ADR-0011）；国内 8 家（DeepSeek / 千问 / 智谱 / Kimi / 豆包 / SiliconFlow / MiniMax / 混元）+ 海外 3 家 + `openai_compatible` 自建网关。Key 存服务端；`/probe` 连通测试。**固定端点的厂商填 `base_url` 会被拒**（`Authorization` 跟着地址走，注册表写死的地址是信任边界） | `test_llm.py`（`TestProviderRegistry`）、`test_settings_api.py`（`TestProviderLiteral` / `TestCustomEndpoint`） |
| F7 | 按项目选服务商与模型，文本/视觉分开 | ✅ | `model_profiles` 表 + `/settings/model-profiles`（CRUD）；客户端 `apps/web` 设置页：档案列表/新建/删除，文本与视觉模型分两个输入 | `test_llm.py`；web 冒烟已验 |
| F8 | 加工成本预估（按牌价，标"估算"） | ✅ | 服务端：`app/llm/pricing.py` 牌价 + `estimate_cost`；引擎首跑把整篇预估计入 `cost_estimate_json.estimated_cny`，每篇落库后比对，实际超预估 1.5 倍即停在 `interrupted` 终态等确认，续跑即视为同意继续。客户端：任务卡展示预估（规则通道显式标"不花钱"）、进度、熔断原因；**续跑前弹确认框**（摆出预估与断点，`JobsPage::confirmResume`） | `test_jobs.py` 费用用例 + `Test成本熔断`；`scripts/smoke_http.py` 通道 B 预估 ¥0 |

## 6.4 资料上传

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F9 | 上传文件/文件夹、分块续传、通道标注 | ✅ | `app/api/routers/files.py` + `upload_sessions` 四端点；SHA-256 指纹去重（**按项目**去重，见 ADR-0007）；原始文件存服务端磁盘。客户端 `apps/web` `upload.ts` + FilesPage：≤50MB 直传、较大文件浏览器端算 SHA-256 后分块上传并跳过已传块、进度回调、通道标注展示 | `test_files.py`（10 用例，含跨项目同内容、删后重传复活）；`scripts/smoke_http.py` |
| F10 | 上传管理、删除文件（级联提示） | ✅ | `GET/DELETE /files`、`GET /files/{id}/raw`、`POST /files/{id}/restore`；`GET /files?include_deleted=true` 回收站视图；删除时实体移入回收站并记 `files.recycle_path`，恢复按它搬回原位。客户端 FilesPage 文件列表（大小/通道/页数）、删除前确认、回收站开关与恢复按钮 | `test_files.py`、`test_projects.py` |

## 6.5 知识图谱型项目

> `categories` / `nodes` / `edges` / `card_quotes` / `flashcards` 五张表已建，
> `nodes.mastery` 有 `no/mid/yes` 约束 —— 依赖 LLM，**没有降级通道**，
> 没有配置 LLM 时建图任务直接 409（`ErrorCode.VALIDATION`）。

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F11 | 图谱加工：解析 → LLM 抽取 → 预览确认 → 入库 | 🟡 | **服务端已完成**：`app/graph/extract.py`（Agent 抽取）→ `merge.py`（跨篇合并）→ 草稿落 `jobs.results_json` → `POST /jobs/{id}/graph-confirm` 确认后 `persist.py` 原子入库（同事务擦除重建）；`GET /projects/{id}/graph` 全量取图；**客户端 `apps/web` GraphPage「图谱」tab**：最近成功 `graph_extract` 任务的草稿预览（删节点 / 调分类 / 改名 / 改概要）→ `graph-confirm` 提交。**视觉通道**：图片（png/jpg/jpeg/webp/gif/bmp）一张一个单元；扫描件 PDF 由 `pypdfium2` 逐页光栅化，按 `GraphExtractor.extract_image_async` → `chat_vision` 抽取（文本模型与视觉模型在模型档案里分开绑） | `test_graph_extract.py`、`test_graph_merge.py`、`test_graph_persist.py`、`test_graph_jobs.py`、`test_api_graph.py`、`test_parse.py`（图片/光栅化）；文本桥接真实 LLM 端到端见 `var_test/graph_image_e2e.py`（缺口 2），图片/扫描件的真实视觉调用待真机验证 |
| F12 | 一级分类（LLM 划分 / 自定义规则 / 手动调整） | ✅ | 抽取 prompt 内建分类划分 + `merge.py` 跨篇同名折叠；多余空分类自动修剪；**自定义规则**：`category_rules` 表 + 迁移，`app/graph/classify.py` 按「文件名 / 篇章标题 × 前缀 / 包含 / 正则」匹配，入库前（`jobs/graph.py::_finish` → `merge_units`）取**第一条命中**整篇归类，未命中保持 LLM 原判；CRUD `GET`/`PUT /projects/{id}/category-rules`（`PUT` 整表覆盖，**数组下标即优先级**，落库为 `priority` 列 —— 早期版本按随机 `id` 升序排，语义上是错的，见迁移 `d4f1a8b6c207`），入口拒空白 pattern / 非法正则；**手动调整**：预览里 `apply_edits` 的 `reassign` 下拉 + 图谱视图**拖节点换列**（`node_category` 弱同步写实体，含跨项目分类挡回） | `test_category_rules.py`、`test_graph_merge.py`、`scripts/smoke_http.py --graph` |
| F13 | 图谱视图（分区着色、搜索高亮、掌握度三色） | ✅ | 节点/边/掌握度随 `GET /projects/{id}/graph` 返回；客户端 `apps/web` GraphPage：按一级分类分列、列头/SVG 元素取 `categoryCssVar` 调色板、搜索高亮（`focusOutline`）、掌握度三色描边 + 左侧色条（`masteryNo/Mid/Yes` token）、点击节点抽屉看概要/出处/改掌握度 | `test_api_graph.py` |
| F14 | 知识卡片（概要 + 摘录 + 出处回看） | ✅ | 卡片数据（`summary`/`quote` 含 `file_id`/`page`/`para`）随 graph API 返回（`quote` 另带 `file_name`，由服务端按 `card_quotes.file_id` 补查，客户端不用再拉文件表）；节点抽屉的「出处：文件名 · 第 N 页」是可点击链接：`downloadFileRaw` 拉原文件 → blob URL + `#page=N`（库中 0 起页号 +1，Chromium/WebView2 内置 PDF 查看器认这个片段）→ 60s 后 revoke。**服务端已支持块级坐标（迁移计划 A-1～A-5）**：引文在原文本里命中时，按 `TextBlock` 记下节点级 `page` 与 0 起 `para`，随 graph API 返回；命中不到 / 视觉通道（无文本层）降级为篇级页号、`para=NULL`。**客户端已支持块级展示（A-6）**：抽屉出处按钮与原文 Modal 标题显示「第 N 页 · 第 M 段」，PDF 拼 `#page=N`（浏览器 PDF 查看器不支持块级高亮，段号仅作标注），txt/md 读回原文按空行切段、拼 `#:~:text=` 文本片段高亮命中段；草稿预览节点同步显示段号。旧草稿 / 视觉通道缺坐标时降级为「第 N 页」或通用文案，不报错；片段读取失败 / 段号越界只打开原文、不高亮。纯逻辑在 `apps/web/src/pages/graphSource.ts`（`check:frontend` 含 11 项单测） | `test_graph_extract.py`、`test_graph_merge.py`、`test_graph_persist.py`、`test_api_graph.py`、`test_parse.py`、`tests/graphSource.test.ts` |
| F15 | 闪卡自测 | 🟡 | **服务端已完成**：`POST /projects/{id}/flashcards/generate`（确定性重建：正面=节点名，背面=概要/摘录，无答案跳过）、`GET /projects/{id}/flashcards?mastery=`、`POST /flashcards/{id}/result`（经 `app/graph/progress.py::next_mastery` 回写掌握度）；**客户端 `apps/web` GraphPage「闪卡」tab**：按掌握度筛选、重建卡组、翻面答题、对/错回传、一轮统计与再来一轮 | `test_api_flashcards.py`、`test_graph_progress.py` |
| F16 | 掌握度统计 | 🟡 | **服务端已完成**：`nodes.mastery` 三态 `no/mid/yes`；`GET /projects/{id}/mastery-stats`（总体+分类聚合）、`PUT /nodes/{id}/mastery`、弱同步实体 `node_mastery`（写回 + LWW）；**客户端 `apps/web` GraphPage**：统计行（未掌握/掌握中/已掌握/掌握率）、节点抽屉改掌握度、分类进度条，三色取 token。**写路径走 `store.save()` 弱同步**：在线 `PUT /nodes/{id}/mastery` 直传，离线入 `node_mastery` 写队列 + LWW 重放（闪卡答题同样：在线走 `/flashcards/{id}/result` 权威推进，离线降级为客户端 `next_mastery` + `node_mastery` 队列） | `test_api_mastery.py`、`test_graph_progress.py`、`packages/sync-engine/tests/engine.test.ts`（`node_mastery` 离线入队/在线重放） |

## 6.6 熟读背诵型项目

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F17 | 加工执行：解析 → 中英对齐 → 入库 | ✅ | `app/jobs/engine.py` 全链路；`POST /jobs`、`/resume`；后台调度见 ADR-0008（绑主 loop + 启动回收孤儿任务）。背诵项目需要中英文本层：图片/扫描件会明确报 `vision_not_supported`（视觉单元只服务图谱抽取）。客户端 `apps/web` JobsPage：按项目/类型建任务、2.5s 轮询进度、取消、失败/中断续跑、显示加工单元与失败单元 | `test_jobs.py`、`test_api_jobs.py`、**`var_test/job_e2e.py`**、`scripts/smoke_http.py` |
| F18 | 中英对齐双通道 + 手动微调 | ✅ | 通道 A `app/align/llm.py`、通道 B `app/align/regular.py`，自动选择已接；**写入通道**：弱同步 `pair_edit`，**按稳定 key `pair_key` 寻址**（客户端拿不到自增主键，服务端 `db.get` 落空时按 `pair_key` 兜底），可改 `zh`/`en`/`seq`，带 `manually_edited`；**拆分 / 合并**：`POST /pieces/{id}/pairs/split`（客户端算好两半，服务端换新 `pair_key` + 继承 `loc_page`）与 `/merge`（仅相邻，中文直拼英文空格连），两者都经 `_renumber_pairs` 把 `seq` 压回 0..n-1 稠密唯一；客户端 RecitePage 改句弹窗 + 复读确认 + **HTML5 拖拽排序** + 拆分/合并弹窗 | `test_align_llm.py`、`test_align.py`、`test_pairs_edit.py`、`test_sync.py::test_pair_edit_accepts_stable_pair_key`、`var_test/quality_e2e.py`、`scripts/smoke_http.py` |
| F19 | 交错背诵舱：按句/按段粒度 + 三档模式 + 计时器 | ✅ | 全部实现，见 ADR-0012。服务端 `pairs.block_no`（原文版面块归属）+ `apps/web` RecitePage 三档（对照阅读 / 遮罩背诵[显示中文·显示英文·都不显示] / 逐句递进[带计时器]）+ 设置页计时默认时长。`last_pos` 仍记句序号，切粒度不毁进度 | `test_parse.py` / `test_jobs.py` / `test_persist.py` / `test_pairs_edit.py` / `apps/web/tests/reciteUnits.test.ts` |
| F19.1 | 背诵单元粒度按句/按段（记篇目，可随时切） | ✅ | `pairs.block_no` 迁移 `c3e91a4b7d55` + 解析管线逐字符块表 + `attribute_blocks()` 归属（只在管线层做，通道内不碰）；粒度开关存客户端 localStorage 按篇目 id（不进弱同步）；`block_no` 缺失的旧篇目整体降级为按句并弹提示；`app/scripts/backfill_block_no.py` 可给旧数据纯机械回填（不碰 LLM） | 同上 |
| F19.2 | 三档模式（原四档合并「中文提示」入「遮罩背诵」） | ✅ | `reciteUnits.ts` 的 `buildUnits()` 按连续 `block_no` 合成单元；**按段时整段渲染**（`renderParagraph()`：中文连成一块、英文连成一块，遮罩也整段一个；逐句编辑/拆并/拖拽改由粒度切到「按句」提供，不再单开折叠区）；遮罩揭示粒度跟随粒度设置；「逐句递进」只渲染当前单元 | `apps/web/tests/reciteUnits.test.ts`（23 例） |
| F19.3 | 背诵计时器（1/3/5 分钟或自定义，全局默认 + 本次临时改） | ✅ | 纯客户端会话态 `idle → running → revealed`，不入库；到时自动揭示或点「完成背诵」提前揭示，揭示才推进 `last_pos`；**揭示后钉住当前单元**（`pinnedIdx`），显示停在刚背完的那段，进度照常落库；控件挂在**单元标题栏右侧**与被控单元同卡片，时长框就地可改（`parseClock`，认 `m:ss` 与全角冒号，半成品输入返回 `null` 保留旧值）+ 预设下拉；默认时长存 settings KV `recite.timer_default_seconds`，设置页可改 | `apps/web/tests/reciteUnits.test.ts` |
| F20 | 篇目管理：已背诵标记、进度 x/n、上次位置 | ✅ | `pieces.recited` / `last_pos`；`PUT /pieces/{id}/progress`；`sync` 的 `piece_progress` | `test_persist.py` |

## 6.7 学习数据与进度

| ID | 需求 | 状态 | 实现 | 测试 |
|---|---|---|---|---|
| F21 | 每项目独立进度存服务端 | ✅ | `pieces.recited`/`last_pos`、`nodes.mastery`；`POST /sync/batch` 重放 | `test_persist.py`、`test_sync.py` |
| F22 | 学习路径闭环（目标 → 计划 → 待办 → 完成） | ✅ | `goals` / `plans` 表；`POST/PATCH/DELETE /plans`（创建必须联网，`/sync/batch` 对不存在实体是 skipped）+ `GET /plans`（逾期优先排序 + `days_until`/`overdue`）+ `GET /plans/daily`（每日待办分桶）；`PUT /projects/{id}/goal`。客户端 `apps/web` Projects 卡片「考试目标」日期 + 倒计时、CheckinPage「阶段计划」新建/编辑/删除 + 「今天待办」完成按钮（离线入队） | `test_projects.py`、`test_plans.py` |
| F23 | 打卡与热力图 | ✅ | `checkins` 表 + `PUT /checkins` + `GET /checkins/{day}`；客户端 `apps/web` CheckinPage（`checkin_items` kv 默认项 + 保存 + 连续天数 + `HeatCell` 30 天五档热力，颜色取 token） | `test_sync.py` |
| F24 | 数据导出（JSON 快照） | ✅ | `GET /export/snapshot` 全量 JSON 快照（业务表 + 已软删项目 + 模型档案 + 密文 Key + 设置，口令哈希剔除）；客户端设置页「导出全量数据」下载 JSON。**还原**：`python -m app.scripts.import_snapshot snapshot.json [--dry-run] [--force]` 整库覆盖导入（先清业务行、保住本机口令哈希），物理文件走 `backup.py` 的 `storage/` 拷回 | `test_export.py` |

## 6.8 本期不做

| 事项 | 状态 |
|---|---|
| 账号体系 / 多用户、社交推荐、遥测、移动原生 App | 🚫 AGENTS.md §7 列为禁止事项 |
| 背诵项目的视觉通道（图片/扫描件做中英对齐） | 🚫 对齐必须有中英文本层，短内容也无法从图里可靠还原双语；图谱项目已支持图片与扫描件 PDF |

---

## 加工管线不变量（AGENTS.md §6）

| 阶段 | 实现 | 测试 | 真实数据 |
|---|---|---|---|
| ① 版面提取（必须 `layout` 模式） | `app/parse/pdf.py` | `test_parse.py` | ✅ |
| ② 页级清洗 | `app/parse/clean.py` | `test_parse.py` | ✅ |
| ③ 块结构识别（正则外置可配置） | `app/parse/blocks.py` | `test_parse.py` | ✅ |
| ④ 语言判别（`zh_ratio < 0.3`） | `app/parse/lang.py` | `test_parse.py` | ✅ |
| ⑤ 段落切分 | `app/parse/blocks.py` | `test_parse.py` | ✅ |
| ⑥ 对齐（段落级，双通道） | `app/align/` | 102 | ✅ 12 篇 / 634 对 |
| ⑦ 质量自检 | `app/align/quality.py` | 32 | ✅ |
| ⑧ 入库（原子 + 拒收不写） | `app/persist.py` | 19 | ✅ |

## 架构决策

见 `docs/adr/`：

| ADR | 决策 |
|---|---|
| [0001](adr/0001-longtext-for-body-columns.md) | 正文列用 LONGTEXT，不靠应用层截断 |
| [0002](adr/0002-stable-unit-key-for-checkpoint.md) | 加工单元用 `index:title` 稳定 key，不拿标题当身份 |
| [0003](adr/0003-piece-and-checkpoint-same-transaction.md) | 篇目写入与 checkpoint 同事务提交 |
| [0004](adr/0004-preserve-unit-status-on-resume.md) | 续跑从 checkpoint 恢复单元状态，不重置为 pending |
| [0005](adr/0005-quality-gate-blocks-persistence.md) | 质量门控在入库前拦，拒收也要记账 |
| [0006](adr/0006-graph-draft-in-results-json-and-wipe-rebuild.md) | 图谱草稿存 `results_json`，确认后同一事务擦除重建 |
| [0007](adr/0007-file-dedup-scope-per-project.md) | 文件去重以 `(project_id, sha256)` 为界，磁盘实体仍按内容寻址复用 |
| [0008](adr/0008-bind-main-loop-and-recover-orphan-jobs.md) | RunManager 绑主事件循环调度，启动时把遗留任务回收为 `interrupted` |
| [0009](adr/0009-password-login-and-hash-derived-session-token.md) | 口令登录 + 会话令牌由口令哈希派生（无会话表） |
| [0010](adr/0010-category-rule-priority-column.md) | 分类规则优先级由显式 `priority` 列承载，不用随机 `id` |
| [0011](adr/0011-provider-registry-single-source-and-custom-endpoint.md) | 服务商注册表为唯一真源；自定义端点仅 `openai_compatible` 开放 |
| [0012](adr/0012-recite-unit-granularity-and-timer.md) | 背诵舱句级对齐 + 段级分组；`last_pos` 与粒度解耦；计时器不入库 |

## 已知缺口（下一阶段的实际入口）

1. ~~Tauri 桌面端：脚手架与前端已完成，编译卡在 Windows SDK~~ —— **已出 exe 并验证启动**。
   `apps/desktop` 原本是三个空目录，现已补齐：
   - **前端**：`src/main.tsx` 只做挂载，页面全部 import 自 `@strayt/web/*`
     （vite alias + tsconfig paths 指到 `apps/web/src`）。**同源，不复制页面** ——
     `npm run build -w @strayt/web` 与 `-w @strayt/desktop` 产出的 JS 资源 hash 完全相同
     （`index-Gat2oVwU.js`，945.39 kB），已验证三次。改动 `apps/web` 桌面端自动同步。
   - **原生层**：`src-tauri/{Cargo.toml,build.rs,tauri.conf.json,capabilities/default.json,src/{main,lib}.rs}`
     + 图标。`lib.rs` 刻意**零 plugin、零业务逻辑**（AGENTS.md §3 红线：解析与 LLM 只在服务端），
     权限只给 `core:default`。窗口 1280×820，devUrl `127.0.0.1:5174`。
   - **产出**：`target\release\strayt-desktop.exe`，3.22 MB，`ProductName: Strayt`、
     `FileVersion: 0.1.0`。**实测启动成功**：窗口标题「学习工作台 Strayt」，
     1293×856（配置 1280×820 + 系统边框），27.6 MB 内存 / 26 线程，stderr 干净。
    - **服务端**：`main.py` 的 CORS `allow_origin_regex` **同时**含 `http://tauri.localhost`
      与 `tauri://localhost`，实测两个 origin 都会回显，而 `evil.example.com` 与
      `http://tauri.localhost.evil.com` 不回（后者是本轮修掉的真 bug —— Windows 上
      WebView2 走的是 `http://tauri.localhost` 而非 `tauri://localhost`，只放行后者时
      桌面端所有请求都是 `failed to fetch`，但网页端 dev 完全正常，很容易误判成前端问题）。

   - **验证**：`npm run check:frontend`（check:tokens → 全仓 typecheck → test → build）全绿；
     `cargo check` 退出码 0 无警告。
   - **遗留**：**MSI/NSIS 安装包打不出来** —— `tauri build` 要从 GitHub 下 WiX 工具链
     （`wixtoolset/wix3` release），本机到 GitHub 的连接时断时续，会报
     `failed to bundle project: Peer disconnected`。**exe 本身不受影响**（Rust 编译已完成），
     要装包时网络能通 GitHub 重跑即可；只想验证编译用
     `npm run tauri:build -w @strayt/desktop -- --no-bundle`（退出码 0，已验证）。
- **已解决**：首次启动停在 Setup 页的障碍已解除。原实现要手输令牌，而令牌在
      `settings.access_token_hash` 里存的是**加盐 PBKDF2**、拿不回明文（§3 红线 5，故意如此），
      所以自动化测试填不进去。现在改为**口令**：库中无口令时 Setup 页直接创建，之后输口令登录
      （ADR-0009）。口令同样只存 Argon2id 哈希，但创建/登录这条 HTTP 路径本身可自动化，
      `scripts/smoke_http.py` 已改为走 `/auth/login` 换会话。
2. ~~图谱型管线服务端已完成，客户端非空但缺真实数据验证~~ —— **已用真实 LLM 跑通文本桥接路径**。
   起因：`地导导图` 的 41 张思维导图（PNG）想变成知识图谱，但服务端只认 PDF，且视觉通道
   一期 `NotImplementedError`。故走「本地 OCR → 合并 txt → 走图谱文本链路」的桥接：
   - **服务端新增纯文本解析**：`app/parse/txt.py`（`TxtParser`，`.txt`/`.md`，认 BOM，GB18030 兜底）
     + `app/parse/__init__.py::parse_document`（按扩展名分发，取代 `build_plan` 里写死的 `PdfParser`）；
   - **图谱按分节切单元**：`app/jobs/engine.py::_graph_units` 按 `===== 标题 =====` 分节，
     每节一个加工单元（标题同时供 F12 按标题/文件名匹配分类规则）；图谱项目不再走「中英篇目」结构扫描；
   - **修掉一个真 bug（只在真实 LLM 上暴露）**：抽取 `_SYSTEM` 提示词从未写明顶层 JSON 键叫 `nodes`，
     deepseek 一律返回 `knowledge_points`，校验器 `data.get("nodes")` 永远取空 → **真模型上图谱必空**。
     已把 `nodes`/`categories` 的完整 JSON 骨架写进提示词，并在 `_validate` 兜底容错 `knowledge_points` 等别名；
   - **验证**：`var_test/graph_image_e2e.py` 用真 deepseek 跑通：前 3 节（57 节点 / 3 分类 /
     32 关联 / 57 引文，¥0.05）与**全量 41 节跑过两遍**（第一遍 639 节点 / 40 分类 / 476 关联 /
     134k token / ¥0.79；第二遍 653 节点 / 40 分类 / 500 关联 / ¥0.82）。两遍都是 `success` +
     **40/41 单元**，失败的那节**每次都不一样**，属 LLM 抽取随机性 + 桥接 OCR 版面损失：引擎按设计
     记进 `failed_units`、标 `retryable`，续跑可重试，不拖垮整任务。
   - **第二遍暴露的是输入侧问题，不是管线 bug**：`相关岛屿及面积` 那节是**三栏表格**，本地 OCR
     把三列拍平成一列（岛名与面积分行、中间隔着别的岛名），模型凑不出一段**在原文中连续存在**的
     逐字引文 → 三个节点引文全部对不上原文被弃 → 该节 `graph_empty`。这正是 §6.8 所说「桥接 OCR
     质量一般」的具体体现；引文门控（逐字回原文核对）是**故意**的防编造闸，不为过它而放水。
     **2026-12-19 补充（迁移计划 C-1～C-4）**：带文本层 PDF 的三栏表格解析已改进——
     `TextBlock` 带真实 `bbox`/`block_no`（pypdfium2 反查），列优先内容流按 layout 视觉行还原、
     压缩对齐空格、warning 聚合成一条，`PARSER_VERSION` 升 v2。**但上述 OCR 桥接 txt 的拍平
     不在此列**（服务端拿到的是已拍平纯文本、无坐标可依）。
     **2026-12-19 补充（迁移计划 C-5～C-8，阶段 2）**：已接入可选外部引擎 MinerU（默认关闭）。
     重传**原始扫描件**后，`build_plan` 收到 `scan_needs_vision` 时优先调本地 `mineru`，
     把它的 JSON 产物按页/阅读顺序回填 `TextBlock`，表格转成 `值 | 值` 逐行文本，
     三栏表格不再拍平，`parser_version = "mineru-2"`；失败只记 warning 回退视觉通道。
     **2026-12-27 实测**：本机装 MinerU 4.5.6（独立 venv `~/.mineru-venv`，默认命令对齐
     `mineru-kit parse … -f middle_json --tier {tier}`），对 108 页无文本层扫描件全本跑通
     （252.5s / 1651 块 / 79709 字 / 10 个表格全部逐行还原），适配层已兼容 4.x
     `docvortex.middle` 与相对路径输入。已拍平的 `daotu.txt` 仍救不了，必须重传原件；
     图谱引文命中率对比仍需真 Key 验证。详见 `docs/开源雷达优化迁移计划.md` C7。
   - **修掉的第二个真 bug（全量 41 节才暴露，`app/graph/extract.py`）**：OCR 材料里混进**孤立的
     英文半角引号**，模型照抄进 `quote` 字段却不转义 → 坏 JSON。而重试只回传一句泛泛的「不是合法
     对象」、**且不回填上一次输出**，模型看不到自己错在哪，两次都在同一位炸（文档说会「把上次的
     错误一起告诉模型」，实际没做到 —— 死代码）。已改为：回传**真实解析错误** + 把上一次输出作为
     `assistant` 轮回填 + 提示词明确要求半角双引号转义。修后单跑原本唯一失败的那节，一次通过
     （10 节点 / ¥0.013）。
   - **视觉通道已接通**：原先 `parse_channel="vision"` 在 `build_plan` 里直接
     `NotImplementedError`，原因是当时既没有 PDF 逐页光栅化，也没有把图片送进
     `chat_vision` 的管线。现在 `app/parse/raster.py` 用 `pypdfium2` 逐页渲染、
     `Pillow` 归一化图片，`build_plan` 为图片/扫描件生成视觉单元，
     `GraphExtractor.extract_image_async` 走视觉模型；扫描件 PDF 在上传侧探测不到，
     由 `scan_needs_vision` 自动切换通道。**背诵项目仍不接视觉**（需要中英文本层）。
     图片/扫描件的真实视觉模型端到端尚未跑过（本机没有可用的视觉 Key），
     目前由假 provider 的单测覆盖消息形状与失败分支。
   - **「视觉模型未启用」不是开关没打开**：DeepSeek / MiniMax / 混元这几家的 API
     没有视觉模型（注册表 `supports_vision=False`，`default_vision` 为空）。
     只绑这类 Key 时，图片/扫描件确实抽不了 —— 必须再加一家支持视觉的服务商
     （千问 / 智谱 / 豆包 / 月之暗面 / 硅基流动 / OpenAI / Anthropic / Gemini），
     或在自建 OpenAI 兼容端点的「视觉模型」里手输本地模型名。现在保存档案时
     会直接拒掉「非视觉厂商 + 模型留空」的组合，任务失败原因也会写明是哪家
     没有视觉模型，不再只显示笼统的「未配置」。
3. ~~F18 只做了一半~~ —— 已补齐：服务端 `POST /pieces/{id}/pairs/split` 与 `/merge`
   （F12/F18 本轮一起做的），客户端 RecitePage 拖拽排序 + 拆分/合并弹窗。
   桌面端因与网页端同源（见缺口 1）自动就有了这套 UI。
   本轮修掉一个真 bug：`SessionLocal` 是 `autoflush=False`，拆分/合并新加的行在
   `_renumber_pairs` 的 SELECT 前没 flush，导致返回列表漏行且新行带着旧 `seq` 与重编号后的
   行**撞 seq**（客户端排序错位）。同时把 `tests/conftest.py` 的 sessionmaker 改成与生产
   逐项对齐（原来 autoflush 默认 True，把这类 bug 全遮住了 —— 见缺口 10）。
4. ~~F8 的"预估与实际差异 >50% 中断"~~ —— 已实现：引擎首跑把整篇预估计入
   `cost_estimate_json.estimated_cny`，每篇落库后比对，超 1.5 倍停在 `interrupted` 终态
   （`b39d0fcb295f` 给 `jobs.status` 加了该值），续跑视为确认继续并关闭熔断。
   网页端展示 `interrupted` 的原因，**续跑前有费用确认弹窗**（F8 闭环）。
   遗留：`interrupted` 现在也用于「服务重启中断」（ADR-0008），两种原因靠 `error` 文本区分，
   客户端文案没细分，但都有续跑入口。
5. ~~客户端未接 F22/F24 UI~~ —— 已做：网页端 CheckinPage 待办完成按钮 + 设置页导出按钮。
6. **F13 依赖双主题 Design Token**（AGENTS.md §4 的硬性要求，样式资源必须物理隔离）。
   `packages/tokens` 双主题 + `packages/ui` 组件层已就绪、`check:tokens` 门禁已通；
   图谱视图已用 `chartCategory` 调色板 + 掌握度三色 token 渲染。
   `check:tokens` 扫的是整个 `apps/`，桌面端页面因与网页端同源**自动同门禁**
   （`src-tauri/target|gen|icons` 已加进 `IGNORE_DIRS`，否则会递归扫爆）。
7. **`app/models/` 是空文件** —— AGENTS.md §5 规划的"领域模型（与 ORM 解耦）"未使用，
   目前 ORM 直接当领域模型用。
8. ~~本轮成果未提交~~ —— **已提交**（`36ae75b`，87 文件 / +10125 −408）：
   F8/F12/F18/F22/F24、认证改造（ADR-0009）、分类规则优先级（ADR-0010）、
   服务商注册表（ADR-0011）、整个 `apps/desktop`、3 个 alembic 迁移与 3 个 ADR 均已入库。
   `apps/desktop/src-tauri/Cargo.lock` 已取消忽略 —— Rust 锁文件要进版本库，
   否则本机与别的机器会解出不同的依赖树。
9. **协议面没有自动化门禁** —— `server/tests/` 全是进程内调用（TestClient 之外不碰 socket），
   「同步路由 + 后台调度」「跨项目同内容上传」「带时区 `client_ts`」这三类问题单测抓不到，
   都是 `scripts/smoke_http.py` 手工跑出来的（ADR-0007 / ADR-0008）。它要活服务端 + 令牌，
   CI 跑不了，所以**改完接口或任务引擎后要手跑一次**（见 AGENTS.md §2）。
10. **测试夹具与生产 session 配置漂移过一次** —— `tests/conftest.py` 原来写
    `sessionmaker(bind=engine)`（autoflush 默认 True），而 `app/db/session.py` 是
    `autoflush=False`。后果是「先 `add` 再 `select` 查不到新行」这类 bug 单测全绿、
    只在 HTTP 层炸（本轮 split/merge 的 seq 撞车就是这样漏出去的）。已改成
    `sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)` 逐项对齐，
    并在注释里写明「生产 session 配置变了这里要一起改」。**再引入新的 session 级配置
    时记得同步**。
11. **校验器抛 `ValueError` 会把 422 变成 500** —— pydantic 把自定义校验器抛的异常对象
    原样留在 `errors()["ctx"]` 里，直接丢给 `JSONResponse` 序列化必炸。本轮加
    `app/core/errors.py::jsonable_errors` 在 422 处理器里过一道（`Field(min_length=...)`
    这类约束失败不受影响，所以以前没暴露）。**新写校验器不用为此操心**，但别绕过它
    直接用 `exc.errors()`。
12. ~~**背诵舱要改三处口径**~~ **已解决** —— 用户实测后提出：原文是一段段的，背诵舱却一句一句；
    「中文提示」与「遮罩背诵」行为重复；「逐句递进」缺计时。需求已定稿（产品说明文档 F19.1~F19.3），
    决策与理由见 [ADR-0012](adr/0012-recite-unit-granularity-and-timer.md)。三处口径：
    - **粒度不进对齐**：`pairs` 仍是句级原子，只另存 `block_no` 供展示时合成段落单元。
      若把对齐本身改成段级，中英句数不等（样板 49 vs 55）会让长度平衡 DP 整篇错位。
    - **进度与粒度解耦**：`last_pos` 永远记句序号，「整段背完」由它推导
      （段内所有 `seq` 都越过 `last_pos` 才算背完）。这样按段/按句来回切不毁进度，旧数据零迁移。
      粒度开关存客户端本地，**不落服务端、不进弱同步队列**（它是阅读偏好不是学习数据）；
      计时默认时长则相反，存服务端 settings。
    - **计时器是纯客户端会话态**，不落库；只有揭示完成才推进 `last_pos`。
    - 附带决策：「中文提示」并入「遮罩背诵」的提示语言选项（中文 / 英文 / 双语都遮）；
      遮罩揭示粒度跟随粒度设置（按段时整段一起揭示）。
13. ~~回收站只进不出 + 没有备份脚本~~ —— **已补**（本轮）：
    - **回收站清理**：`Storage.purge_recycle()` 早就写了但**没有调用点**，`recycle_retention_days`
      等于没生效。现在 `app/maintenance.py::purge_expired` 把三件事串起来：回收站超期实体、
      `deleted_at` 超期的 `files` 行（外键 CASCADE 连带 jobs/pieces/引文）、超期未完成的分块上传
      会话与残留分片。调用点两处：`app.main.lifespan` 启动清一次 + 每 24 小时一次后台任务；
      手动入口 `python -m app.scripts.purge_recycle [--dry-run] [--keep-days N]`。
      顺带修掉一个**从没被执行过所以没暴露的 bug**：`purge_recycle` 拿 `fromtimestamp(tz=UTC)`
      （aware）跟 `utcnow()`（naive）比较，一跑就 `TypeError`。
    - **备份**：`python -m app.scripts.backup`（`--keep-days`、`--no-storage`）。产物是
      `<data_dir>/backup/<时间戳>/{db.sql, storage/, manifest.json}`：`mysqldump --single-transaction`
      全库 + 原始文件复制 + 行数/字节数清单，写完先落 `.partial-` 再改名，避免半个备份被轮转当成有效。
      `mysqldump` 查找顺序 `--mysqldump` → `STRAYT_MYSQLDUMP` → `PATH` → 本机常见位置（免安装 ZIP
      不在 PATH 里）；密码走 `MYSQL_PWD`，不进命令行。保留天数 `backup_retention_days`（默认 14）。
    - **项目硬删**延后到这里，见下一条。

14. ~~回收站只进不出~~ —— **已补**（本轮，第 2 批）：
    - **文件恢复**：原 `DELETE /files/{id}` 只置 `deleted_at`，`to_recycle()` 的返回值被丢掉，
      实体进了回收站却没人记得路径 → 没有恢复入口。新增 `files.recycle_path`（迁移
      `e7b1c9d2f4a6`）记录回收站内相对路径，`POST /files/{id}/restore` 按它搬回内容寻址路径；
      历史软删行该列为 NULL，退化为「按内容寻址路径探测实体」，探不到就 409 让用户重传，不猜。
      `GET /files?include_deleted=true` 提供回收站列表；客户端 FilesPage 加「回收站」开关与恢复按钮。
    - **项目删除搬文件**：`delete_project` 现在先把项目内活文件搬进回收站并置 `deleted_at`，
      `restore_project` 一并搬回。`purge_expired` 在硬删项目行前，把历史「删项目没搬文件」留下的
      活文件补搬进回收站（避免 ORM cascade 删行后变成磁盘孤儿）。
    - **项目名唯一**：`create_project` / `rename_project` 查同名活项目 → 409；刻意不加 DB 唯一索引
      （软删后要能重用同名），单用户场景应用层足够，代码注释写明竞态取舍。
    - **导入**：`app/scripts/import_snapshot.py`，与 `backup.py` 成对使用；限制写在脚本 docstring
      （口令哈希不入快照、Key 密文依赖 `server/.env`、磁盘实体要单独拷回）。
    - **多路径外键陷阱**（删项目时踩到，`purge_expired` 已修）：`nodes` 同时挂在
      `projects → nodes`（CASCADE）与 `projects → categories → nodes`（SET NULL）上，
      一条 `DELETE FROM projects` 让 InnoDB 两条路径打架 → `1452 ... (nodes_ibfk_2)`，
      整个清理事务回滚，**有图谱数据的过期项目永远清不掉**（`purge_safely` 只记日志，
      所以静默）。修法是删项目行前先 `DELETE FROM nodes WHERE project_id = ?`，
      `categories` 的 SET NULL 就没有作用对象。全库仅此一处非 CASCADE 外键与级联路径冲突
      （另两处 SET NULL 在 `model_profiles → api_keys`，与项目删除无关）。
      回归用例：`test_maintenance.py::test_purges_expired_project_with_graph_rows`。
