"""视觉通道的图片来源：图片文件归一化 + PDF 逐页光栅化。

图谱抽取允许两类视觉输入：

1. **图片文件**（PNG / JPEG / WebP / GIF / BMP）—— 一张图就是一个加工单元；
2. **扫描件 PDF** —— 没有文本层，必须先把页面渲染成位图再交给视觉模型。

这里只负责「把磁盘上的东西变成模型能吃的 ``(bytes, mime)``」，不碰 LLM，
也不写库。图片统一缩到长边 :data:`MAX_IMAGE_SIDE` 以内并转成 JPEG：视觉
模型按像素计费，原图动辄 4000px 宽既贵又没有额外收益；文本类资料 2000px
足够看清小字。

**依赖说明**：``pypdfium2`` 与 ``Pillow`` 本来是 ``pdfplumber`` 的传递依赖，
这里显式用到，所以 ``pyproject.toml`` 把它们提到直接依赖，避免哪天
pdfplumber 换实现把光栅化悄悄弄坏。
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

from app.parse.base import ParseError

#: 允许的图片扩展名（与 ``app/api/routers/files.py`` 的白名单保持一致）。
IMAGE_EXTENSIONS: tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")

#: 长边上限。超过就等比缩小，避免把 4K 截图原样送进视觉模型。
MAX_IMAGE_SIDE = 2000

#: PDF 光栅化分辨率。A4 在 144dpi 下约 1190×1684，正文小字仍可辨认。
DEFAULT_DPI = 144


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTENSIONS


def _encode(im) -> tuple[bytes, str]:
    """PIL 图像 → JPEG 字节。统一 JPEG 是为了让各家视觉接口都能吃。"""
    im = im.convert("RGB")
    im.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    buf = BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue(), "image/jpeg"


def load_image(path: Path) -> tuple[bytes, str]:
    """读取并归一化一张图片。损坏或不是图片时抛 ``ParseError``。"""
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as exc:  # pragma: no cover - 依赖缺失属于部署问题
        raise ParseError("no_parser", "缺少 Pillow 依赖，无法处理图片") from exc

    try:
        with Image.open(path) as im:
            im.load()
            return _encode(im)
    except UnidentifiedImageError as exc:
        raise ParseError("bad_image", f"无法识别图片格式（文件可能已损坏）：{path.name}") from exc
    except OSError as exc:
        raise ParseError("bad_image", f"图片读取失败：{exc}") from exc


def _open_pdf(path: Path):
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover
        raise ParseError("no_parser", "缺少 pypdfium2 依赖，无法渲染 PDF 页面") from exc
    try:
        return pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise ParseError("no_parser", f"PDF 无法打开（可能已损坏或已加密）：{exc}") from exc


def pdf_page_count(path: Path) -> int:
    """PDF 页数。不依赖文本层，所以扫描件也能数。"""
    pdf = _open_pdf(path)
    try:
        return len(pdf)
    finally:
        pdf.close()


def render_pdf_page(path: Path, index: int, *, dpi: int = DEFAULT_DPI) -> tuple[bytes, str]:
    """把 PDF 的某一页渲染成 JPEG 字节。``index`` 是 0 起页号。"""
    pdf = _open_pdf(path)
    try:
        if index < 0 or index >= len(pdf):
            raise ParseError("no_parser", f"PDF 页号越界：{index}（共 {len(pdf)} 页）")
        page = pdf[index]
        try:
            bitmap = page.render(scale=dpi / 72)
            try:
                im = bitmap.to_pil()
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        pdf.close()
    return _encode(im)


def load_unit_image(path: Path, page: int | None) -> tuple[bytes, str]:
    """加工单元取图：``page is None`` 表示图片文件，否则是 PDF 的某一页。"""
    if page is None:
        return load_image(path)
    return render_pdf_page(path, page)
