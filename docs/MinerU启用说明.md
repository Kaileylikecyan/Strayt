# MinerU 可选解析引擎 · 启用说明

> 对应迁移计划 [主题 C 阶段 2（C-5～C-8）](开源雷达优化迁移计划.md)。
> 功能**默认关闭**，只作为本机外部 CLI 调用，不进入核心依赖、不上传文件。

---

## 1. 它解决什么问题

扫描件 PDF（无文本层）过去走「图片 → OCR → txt」桥接，OCR 阶段会把多栏/表格拍平成纯文本，
服务端拿到的 `daotu.txt` 没有坐标也没有行列结构，图谱引文无法逐字命中。

启用 MinerU 后，服务端直接对**原始扫描件 PDF** 做版面检测 + OCR + 表格还原：

- 表格 `table_body`（HTML）转成 `值 | 值` 逐行文本，同一行的列仍在同一行；
- 按 `page_idx` 和阅读顺序回填 `TextBlock`，丢弃页眉/页脚/页码；
- 解析结果标记 `parser_version = mineru-2`，与内置解析器的 `"2"` 区分；
- 不猜坐标（只回填 `block_no`，`bbox` 留 `None`），遵循 A-1「宁可没有坐标，也不要错坐标」。

**触发范围**：只对**图谱项目**的扫描件 PDF 生效（`build_plan` 收到 `scan_needs_vision` 时）；
带文本层 PDF 仍走内置解析器，图片与背诵项目不走 MinerU。
**失败策略**：命令缺失 / 超时 / 非零退出 / 坏 JSON / 空结果 → 服务端记 warning 并**回退视觉通道**，
不会静默降级成拍平文本，也不会把失败误判成「资料没有内容」。

---

## 2. 安装

### 本机现状（已装好，可跳过本节）

- 独立 venv：`C:\Users\10698\.mineru-venv`，MinerU **4.5.6**
- basic 档 ONNX 模型已缓存到 `~/.cache/modelscope`（约 400MB），之后全本地推理，无需联网
- `jieba==0.42.1` 只有 sdist、构建被安全钩子拦，已从 uv 缓存直接复制纯 Python 包到该 venv

### 新机器安装步骤

```powershell
uv venv C:\Users\<用户名>\.mineru-venv --python 3.12
uv pip install --python C:\Users\<用户名>\.mineru-venv\Scripts\python.exe `
  "mineru>=4.0,<5" --index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

验证 CLI 可用：

```powershell
C:\Users\<用户名>\.mineru-venv\Scripts\mineru-kit.exe parse --help
```

若 `jieba` 构建被拦，它就是纯 Python 包：从 uv 缓存里找到 `jieba/jieba` 目录，连同最小
`jieba-0.42.1.dist-info/METADATA` 一起复制到 `.mineru-venv\Lib\site-packages` 即可。

> 许可提醒：MinerU 使用 Apache-2.0 **附加条件 + 商业使用条款**。因此 Strayt 只把它当外部
> 可选工具调用，不复制其代码、不设为默认依赖。`server/pyproject.toml` 的 `mineru = []`
> 只是标记用 optional extra，不安装任何重量级依赖。

---

## 3. 启用方式

### 方式 A：临时启用（当前终端会话）

在**启动服务端之前**，于同一个 PowerShell 终端执行：

```powershell
$env:STRAYT_MINERU_ENABLED = "true"
$env:MINERU_MODEL_SOURCE = "modelscope"   # 国内镜像，首次解析自动下载 basic 档模型
$env:STRAYT_MINERU_COMMAND = "C:/Users/10698/.mineru-venv/Scripts/mineru-kit.exe parse {input} -o {output} -f middle_json --tier {tier}"
$env:STRAYT_MINERU_TIER = "basic"
$env:STRAYT_MINERU_TIMEOUT = "1200"

cd C:\Users\10698\Desktop\study-studio\server
uv run uvicorn app.main:app --reload --port 8000
```

> **`MINERU_MODEL_SOURCE` 必须设在启动服务端的 shell 里**（或设为系统环境变量）。
> 它不带 `STRAYT_` 前缀，是传给 MinerU 子进程的外部变量；只写进 `server/.env` **不会**
> 被注入子进程环境。海外网络环境可以不设（默认从 HuggingFace 拉模型）。

### 方式 B：持久化启用（`server/.env`）

`server/.env` 不进 git，`STRAYT_` 前缀的配置会自动被服务端加载，重启后仍生效：

```dotenv
STRAYT_MINERU_ENABLED=true
STRAYT_MINERU_COMMAND=C:/Users/10698/.mineru-venv/Scripts/mineru-kit.exe parse {input} -o {output} -f middle_json --tier {tier}
STRAYT_MINERU_TIER=basic
STRAYT_MINERU_TIMEOUT=1200
```

启动服务端时仍需在终端补一句（仅需一次，或设成系统环境变量）：

```powershell
$env:MINERU_MODEL_SOURCE = "modelscope"
uv run --project server uvicorn app.main:app --port 8000
```

### 关闭

把 `STRAYT_MINERU_ENABLED` 设为 `false` 或从 `.env` 删掉，重启服务端即可。关闭后
`file_parses` 旧记录不受影响，只是不再调用 MinerU。

---

## 4. 配置项一览

定义见 `server/app/core/config.py`；命令行拼装与产物读取见 `server/app/parse/mineru.py`。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `STRAYT_MINERU_ENABLED` | `false` | 总开关。仅扫描件 PDF 触发，失败回退视觉通道 |
| `STRAYT_MINERU_COMMAND` | `mineru-kit parse {input} -o {output} -f middle_json --tier {tier}` | 命令模板，按 `shlex.split` 分词后替换占位符；**必须包含 `{input}` 与 `{output}`**，`{tier}` 可选。exe 路径含空格时给路径本身加引号 |
| `STRAYT_MINERU_TIER` | `basic` | 替换模板里的 `{tier}`；4.x 支持 `flash` / `basic` / `standard` / `advanced`。档位越高越准但越慢、模型越大 |
| `STRAYT_MINERU_TIMEOUT` | `1200` | 子进程超时（秒）。超时按失败处理并回退，不拖死后台任务 |
| `MINERU_MODEL_SOURCE` | 外部变量，默认 HuggingFace | 设为 `modelscope` 走国内镜像；**不属于 `STRAYT_` 配置，不要写进 `server/.env` 期望生效** |

版本差异：上面的默认命令针对实测的 **MinerU 4.5.x**。如果改回 2.x，把命令模板改成
`mineru -p {input} -o {output}` 即可，无需改代码；产物读取兼容 `*_content_list.json`、
`*_content_list_v2.json`、`*_middle.json`（2.x）与 `<stem>.json` / `docvortex.middle`（4.x）。

---

## 5. 使用与验证

1. **重传原始扫描件 PDF**。已拍平的 `daotu.txt` 救不了——拍平发生在 OCR 阶段，必须让 MinerU
   从原件重解析。之前回退过视觉通道的扫描件，启用后再跑加工任务会自动重试并回到文本通道。
2. 发起图谱项目加工任务，观察服务端日志：
   - 成功：出现 `MinerU 外部引擎解析（basic）：N 个版面块`；
   - 失败：出现 `MinerU 解析 <文件名> 失败，回退原通道：<原因>`，任务 warning 里会有
     `MinerU 未启用或解析失败，已回退视觉通道（原因见服务端日志）`。
3. 查 `file_parses` 行确认口径：`channel = "text"`、`parser_version = "mineru-2"`。

### 手工冒烟（不启动服务端，单独验证命令模板）

```powershell
$env:MINERU_MODEL_SOURCE = "modelscope"
& "C:/Users/10698/.mineru-venv/Scripts/mineru-kit.exe" parse `
  "C:/Users/10698/Desktop/study-studio/server/fixtures/daoyouci.pdf" `
  -o "C:/Users/10698/Desktop/study-studio/server/var_test/mineru_smoke" `
  -f middle_json --tier basic --pages 1-3
```

成功会在输出目录生成 `<stem>.json`（`schema = docvortex.middle`）。

---

## 6. 性能基线（本机实测）

2026-12-27，MinerU 4.5.6 / basic 档 / Intel Arc 集显 DML + CPU，
真实扫描件 `var/storage/e2/f7/…pdf`（54MB / 108 页 / 无文本层，导游考试资料）：

| 指标 | 结果 |
|---|---|
| 全本耗时 | 252.5 秒（约 0.43 页/秒） |
| 产出 | 1651 块 / 79709 字符 / 108 页，页眉页脚页码全丢弃 |
| 表格还原 | 10 个表格全部以 `值 \| 值` 逐行还原（含五栏世界遗产表、三栏省份项目表） |
| 模型下载 | 首次约 400MB（30–50MB/s），之后全本地缓存 |

108 页在默认 `1200` 秒超时内余量充足；若一次上传数百页的大部头，可适当调高
`STRAYT_MINERU_TIMEOUT`，或先按页拆分成多个 PDF。

---

## 7. 常见问题

| 现象 | 原因与处理 |
|---|---|
| 日志 `找不到 MinerU 命令` | `STRAYT_MINERU_COMMAND` 的第一个词不在 PATH；改成 `mineru-kit.exe` 的完整路径 |
| 启动即 `超过 Ns 未完成，已回退` | 首次模型下载 + 大文件推理超时；确认 `MINERU_MODEL_SOURCE=modelscope` 并调高 `STRAYT_MINERU_TIMEOUT` |
| 日志 `未找到 content_list/middle JSON 产物` | 命令模板里 `-o {output}` 漏了或输出格式参数不支持；先跑第 5 节手工冒烟核对 CLI 参数 |
| 缺少 `{input}` / `{output}` 占位符 | `build_command` 强校验，补回占位符 |
| 解析成功但表格仍拍平 | 检查是否用了 2.x 命令模板但仍指向 4.x 的 exe，或该表格本身是图片嵌在正文中 |
| 已上传的 `daotu.txt` 没变化 | 它是旧 OCR 桥接产物，不会被重解析；必须重传原始扫描件 |
| 背诵项目没有反应 | 背诵项目需要中英文本层对齐，扫描件/图片不走 MinerU，直接报 `vision_not_supported` |

---

## 8. 尚未验证的边界

- 版面还原与表格结构化已在真实扫描件上实测通过；
- **「图谱引文命中率 / `graph_empty` 失败率对比」未跑**——需要真实视觉模型 Key 与整库重跑，
  目前只有 mock 单元测试（17 项）覆盖回退与链路行为。
