"""解析器注册与按扩展名分发。

``build_plan`` 原来写死 ``PdfParser``；随着「图片 → OCR → 文本」桥接
（ADR-0013）引入纯文本输入，改为按扩展名挑选解析器。图片直接走视觉通道
（``ImageParser`` 只校验文件并标记页图，文字识别由图谱抽取调视觉模型完成）。
"""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.config import get_settings
from app.parse.base import ParsedDoc, ParseError, Parser
from app.parse.image import ImageParser
from app.parse.mineru import MineruParser
from app.parse.pdf import PdfParser
from app.parse.txt import TxtParser

log = logging.getLogger(__name__)

_PARSERS: tuple[Parser, ...] = (PdfParser(), TxtParser(), ImageParser())


def parse_document(path: Path) -> ParsedDoc:
    """按扩展名选择解析器并解析。没有匹配的解析器抛 ``ParseError``。"""
    ext = path.suffix.lower()
    for parser in _PARSERS:
        if ext in parser.extensions:
            return parser.parse(path)
    raise ParseError("no_parser", f"没有可用的解析器处理 {ext or '（无扩展名）'} 文件")


def try_mineru_pdf(path: Path) -> ParsedDoc | None:
    """扫描件 PDF 的可选外部解析（迁移计划 C-5/C-6）。

    默认关闭；启用后失败**只记日志返回 None**，由调用方回退视觉通道并把原因
    写进 warning。绝不把「MinerU 失败」误当成「这份资料没有内容」，更不会因为
    启用外部引擎就静默上传文件——整个调用只有本机子进程。
    """
    settings = get_settings()
    if not settings.mineru_enabled:
        return None
    try:
        return MineruParser().parse(path)
    except ParseError as exc:
        log.warning("MinerU 解析 %s 失败，回退原通道：%s", path.name, exc.message)
        return None


__all__ = ["parse_document", "try_mineru_pdf"]
