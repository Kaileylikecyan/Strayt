"""① 图片解析（PNG / JPEG / WebP / GIF / BMP）。

图片没有文本层，所以这里**不产出 ``TextBlock``**：它的作用是校验文件确实是
图片，并把「这张图在哪」交给上层（``build_plan`` 用它生成视觉加工单元）。
真正的文字识别由视觉模型在图谱抽取时完成，不在解析层做 —— 解析层不调 LLM。

``page`` 恒为 0：一张图就是一个页面，出处回看对它没有更多页可指。
"""

from __future__ import annotations

from pathlib import Path

from app.parse.base import ParsedDoc, ParseError, Parser
from app.parse.raster import IMAGE_EXTENSIONS


class ImageParser(Parser):
    name = "image"
    extensions = IMAGE_EXTENSIONS

    def parse(self, path: Path) -> ParsedDoc:
        if not path.exists():
            raise ParseError("no_parser", f"文件不存在：{path}")
        try:
            from PIL import Image, UnidentifiedImageError
        except ImportError as exc:  # pragma: no cover
            raise ParseError("no_parser", "缺少 Pillow 依赖，无法处理图片") from exc

        try:
            with Image.open(path) as im:
                im.verify()
        except UnidentifiedImageError as exc:
            raise ParseError(
                "bad_image", f"无法识别图片格式（文件可能已损坏）：{path.name}"
            ) from exc
        except OSError as exc:
            raise ParseError("bad_image", f"图片读取失败：{exc}") from exc

        return ParsedDoc(channel="vision", page_count=1, page_images=[str(path)])
