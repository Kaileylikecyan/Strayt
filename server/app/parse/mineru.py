"""① 可选外部版面解析引擎 MinerU（迁移计划 C-5）。

**定位**：这是外部工具适配层，不是 Strayt 自己的解析器。MinerU 负责扫描件的
版面检测 / OCR / 表格还原，Strayt 只读取它的 ``content_list.json``（或
``middle.json``），按阅读顺序回填 ``TextBlock(page, order, text)``。

**为什么需要它**：阶段 1 的 layout 视觉行还原只救得了「带文本层 PDF」。真实
失败案例是本地 OCR 桥接出来的 ``daotu.txt``——拍平发生在 OCR 阶段，服务端拿到
的已是无坐标纯文本，无从还原三栏表格。MinerU 直接重解析**原始扫描件**，表格
以 ``table_body``（HTML）保留行列结构，这里把它转成可读的逐行文本，引文才能
在原文里连续命中（见 RTM 缺口 2）。

**纪律**（与 A-1 / C-1 一致）：

- 默认关闭（``mineru_enabled=False``），只有扫描件 PDF 才尝试；
- 只跑本地子进程，不复制 MinerU 代码、不设默认依赖、不上传文件；
- 失败（命令缺失 / 超时 / 退出码非 0 / 坏 JSON / 空结果）一律抛 ``ParseError``，
  由调用方记 warning 并回退视觉通道，绝不静默降级成拍平文本；
- 标题的 ``#`` 之类 Markdown 标记**不加进正文**——引文核对要逐字命中原文；
- 不猜坐标：MinerU 的 bbox 原点/量纲随版本变化，这里只回填 ``block_no``，
  ``bbox`` 留 None（宁可没有坐标，也不要错坐标）。

**输出格式**：MinerU 版本差异较大，兼容四种常见产物（优先级从高到低）：

1. ``*_content_list.json`` —— 扁平数组，每项带 ``type`` / ``page_idx`` / ``text``；
2. ``*_content_list_v2.json`` —— 分页数组，每页一组块，正文藏在 ``content`` 里；
3. ``*_middle.json`` —— 2.x 的 ``pdf_info[].preproc_blocks[].lines[].spans[].content``；
4. ``<stem>.json`` —— 4.x 的 ``docvortex.middle``（``pages[].blocks[].content[]``，实测 4.5.6）。
"""

from __future__ import annotations

import html as html_lib
import json
import logging
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.parse.base import PARSER_VERSION, ParsedDoc, ParseError, Parser, TextBlock
from app.parse.lang import annotate

log = logging.getLogger(__name__)

#: 与内置解析器的版本号分开，便于「换模型重试」时区分口径（列宽 32 够用）。
MINERU_PARSER_VERSION = f"mineru-{PARSER_VERSION}"

#: 这些块是页眉页脚/页码，不是正文；混进引文核对只会制造假命中。
_SKIP_TYPES = frozenset({"page_number", "page_footnote", "aside_text", "footer", "header"})

_TAG = re.compile(r"(?s)<[^>]+>")
_CELL_END = re.compile(r"(?i)</t[dh]>")
_ROW_END = re.compile(r"(?i)</tr>")
_BR = re.compile(r"(?i)<br\s*/?>")
_SPACES = re.compile(r"[ \t\u3000]+")


def _table_to_text(table_body: str) -> str:
    """把 MinerU 的 ``table_body``（HTML）转成可读的逐行文本。

    三栏表格的引文要能逐字命中，关键是**同一行的列要在同一行文本里**，而不是
    像 OCR 桥接那样把三列拍成一列。用 `` | `` 作列分隔，既能保住行结构，也不会
    在原文里凭空造出难以匹配的字符序列。
    """
    if not table_body:
        return ""
    s = _CELL_END.sub(" | ", table_body)
    s = _ROW_END.sub("\n", s)
    s = _BR.sub("\n", s)
    s = _TAG.sub("", s)
    s = html_lib.unescape(s)
    lines = [_SPACES.sub(" ", ln).strip(" |") for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def _v2_text(item: dict[str, Any]) -> str:
    """从 content_list_v2 的块里尽力取出正文（结构随版本变化，做递归兜底）。"""
    content = item.get("content")
    if isinstance(content, dict):
        for key in ("text", "content", "paragraph_content", "title_content", "table_body"):
            val = content.get(key)
            if isinstance(val, str) and val.strip():
                return _table_to_text(val) if key == "table_body" else val
            if isinstance(val, list):
                parts = [_v2_text(x) if isinstance(x, dict) else str(x) for x in val]
                joined = "\n".join(p for p in parts if p)
                if joined:
                    return joined
    for key in ("text", "table_body"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return _table_to_text(val) if key == "table_body" else val
    return ""


def _item_text(item: dict[str, Any]) -> str:
    """取一个内容块的正文。不添加标题 ``#``、公式 ``$$`` 等装饰性标记。"""
    typ = str(item.get("type") or "text")
    if typ in _SKIP_TYPES:
        return ""
    if typ == "image":
        caps = item.get("img_caption") or item.get("image_caption") or []
        if isinstance(caps, list):
            return "\n".join(str(c) for c in caps if c)
        return str(caps) if caps else ""
    if typ == "table":
        body = item.get("table_body")
        if isinstance(body, str) and body.strip():
            return _table_to_text(body)
        # 4.x middle 归一化后表格正文已经是逐行文本，落在 text 里
        return _v2_text(item)
    text = item.get("text")
    if isinstance(text, str) and text.strip():
        return text
    return _v2_text(item)


def _page_of(item: dict[str, Any], fallback: int) -> int:
    """0 起页号。MinerU 的 ``page_idx`` 就是 0 起，与 ``TextBlock.page`` 同口径。"""
    raw = item.get("page_idx", item.get("page_number", fallback))
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return max(0, int(fallback))


def _content_text(value: Any) -> str:
    """递归取出 4.x middle JSON 的 ``blocks[].content`` 文本 / 表格 HTML。"""
    if isinstance(value, str):
        return _table_to_text(value) if "<table" in value.lower() else value
    if isinstance(value, list):
        return "\n".join(p for p in (_content_text(x) for x in value) if p)
    if isinstance(value, dict):
        typ = str(value.get("type") or "")
        if typ in _SKIP_TYPES:
            return ""
        for key in ("table_body", "html", "text", "content", "markdown"):
            val = value.get(key)
            if val is not None:
                got = _content_text(val)
                if got:
                    return got
    return ""


def _middle_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    """展平 middle JSON：兼容 4.x ``docvortex.middle`` 与 2.x ``pdf_info``。"""
    out: list[dict[str, Any]] = []
    if isinstance(data.get("pages"), list):
        # 4.x：{"schema": "docvortex.middle", "pages": [{"page_idx": 0, "blocks": [...]}]}
        for page in data["pages"]:
            if not isinstance(page, dict):
                continue
            page_idx = _page_of(page, 0)
            for block in page.get("blocks") or []:
                if not isinstance(block, dict) or str(block.get("type") or "") in _SKIP_TYPES:
                    continue
                text = _content_text(block.get("content"))
                if text:
                    out.append(
                        {"type": block.get("type", "text"), "page_idx": page_idx, "text": text}
                    )
        return out

    for page in data.get("pdf_info") or []:
        if not isinstance(page, dict):
            continue
        page_idx = _page_of(page, 0)
        for block in page.get("preproc_blocks") or page.get("para_blocks") or []:
            if not isinstance(block, dict):
                continue
            parts: list[str] = []
            for line in block.get("lines") or []:
                if not isinstance(line, dict):
                    continue
                for span in line.get("spans") or []:
                    if not isinstance(span, dict):
                        continue
                    if span.get("type") in ("text", "inline_equation", "interline_equation"):
                        content = span.get("content")
                        if isinstance(content, str) and content:
                            parts.append(content)
            if parts:
                out.append(
                    {
                        "type": block.get("type", "text"),
                        "page_idx": page_idx,
                        "text": "\n".join(parts),
                    }
                )
    return out


def _flatten_items(data: Any) -> list[dict[str, Any]]:
    """归一化三种 JSON 形态为 ``[{type, page_idx, text|table_body}, ...]``。"""
    if isinstance(data, dict):
        return _middle_items(data)
    if not isinstance(data, list):
        raise ParseError("mineru_bad_json", "MinerU 输出既不是数组也不是 middle.json 对象")

    items: list[dict[str, Any]] = []
    if data and isinstance(data[0], list):
        # content_list_v2：顶层按页分组
        for page_idx, page in enumerate(data):
            if not isinstance(page, list):
                continue
            for item in page:
                if isinstance(item, dict):
                    items.append({**item, "page_idx": item.get("page_idx", page_idx)})
    else:
        for item in data:
            if isinstance(item, dict):
                items.append(item)
    return items


def _find_json(outdir: Path) -> Path:
    """按优先级找 MinerU 产物。找不到抛 ParseError，交给调用方回退。"""
    candidates = [p for p in outdir.rglob("*.json") if p.is_file()]
    for suffix in ("_content_list.json", "_content_list_v2.json", "_middle.json"):
        hits = [p for p in candidates if p.name.lower().endswith(suffix)]
        if hits:
            return sorted(hits)[0]
    # 4.x `mineru-kit parse -f middle_json` 直接输出 <stem>.json（docvortex.middle）
    hits = [p for p in candidates if p.parent == outdir]
    if hits:
        return sorted(hits)[0]
    raise ParseError("mineru_no_json", "MinerU 完成后未找到 content_list/middle JSON 产物")


def build_command(template: str, *, path: Path, outdir: Path, tier: str) -> list[str]:
    """分词后替换占位符——路径含空格时仍是单个 argv 元素。"""
    parts = shlex.split(template)
    if not parts:
        raise ParseError("mineru_config", "mineru_command 为空")
    if not any("{input}" in p for p in parts) or not any("{output}" in p for p in parts):
        raise ParseError("mineru_config", "mineru_command 必须包含 {input} 与 {output} 占位符")
    return [
        p.replace("{input}", str(path)).replace("{output}", str(outdir)).replace("{tier}", tier)
        for p in parts
    ]


class MineruParser(Parser):
    """调外部 ``mineru`` 解析扫描件 PDF，按阅读顺序回填带页号的文本块。"""

    name = "mineru"
    extensions = (".pdf",)
    version = MINERU_PARSER_VERSION

    def parse(self, path: Path) -> ParsedDoc:
        settings = get_settings()
        if not path.exists():
            raise ParseError("no_parser", f"文件不存在：{path}")
        # 子进程 cwd 是临时输出目录，必须把输入路径转绝对路径，否则相对路径找不到文件
        path = path.resolve()
        with tempfile.TemporaryDirectory(prefix="strayt-mineru-") as tmp:
            outdir = Path(tmp)
            cmd = build_command(
                settings.mineru_command,
                path=path,
                outdir=outdir,
                tier=settings.mineru_tier,
            )
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=settings.mineru_timeout,
                    cwd=outdir,
                    check=False,
                )
            except FileNotFoundError as exc:
                raise ParseError(
                    "mineru_unavailable", f"找不到 MinerU 命令：{cmd[0]}（可改 mineru_command）"
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise ParseError(
                    "mineru_timeout", f"MinerU 超过 {settings.mineru_timeout}s 未完成，已回退"
                ) from exc
            except OSError as exc:
                raise ParseError("mineru_failed", f"无法启动 MinerU：{exc}") from exc

            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip()[-500:]
                raise ParseError(
                    "mineru_failed", f"MinerU 退出码 {proc.returncode}：{tail or '无错误输出'}"
                )

            json_path = _find_json(outdir)
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ParseError("mineru_bad_json", f"MinerU JSON 无法读取：{exc}") from exc

            items = _flatten_items(data)
            blocks: list[TextBlock] = []
            per_page: dict[int, int] = {}
            for item in items:
                text = _item_text(item).strip()
                if not text:
                    continue
                page = _page_of(item, 0)
                b = TextBlock(
                    text=text, page=page, order=len(blocks), block_no=per_page.get(page, 0)
                )
                per_page[page] = per_page.get(page, 0) + 1
                b.zh_ratio = annotate(b.text)
                blocks.append(b)

        if not blocks:
            raise ParseError("mineru_empty", "MinerU 未产出任何正文，已回退")

        page_count = max(b.page for b in blocks) + 1
        warnings = [f"MinerU 外部引擎解析（{settings.mineru_tier}）：{len(blocks)} 个版面块"]
        return ParsedDoc(
            channel="text",
            page_count=page_count,
            blocks=blocks,
            parser_version=MINERU_PARSER_VERSION,
            warnings=warnings,
        )


__all__ = ["MINERU_PARSER_VERSION", "MineruParser", "build_command"]
