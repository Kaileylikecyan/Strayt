"""解析层公共数据结构与协议。

管线（AGENTS.md §6）：

    ①版面提取 → ②页级清洗 → ③块结构识别 → ④语言判别 → ⑤段落切分
                                                              ↓
                        ⑥对齐(A:LLM / B:直配) → ⑦质量自检 → ⑧入库

本文件只定义 ①②④⑤ 产物的形状与解析器协议；③ 在 ``blocks.py``，
⑥⑦⑧ 在 ``app/align`` 与 ``app/jobs``。

一条硬约束贯穿全文件：**``loc_page``（0 起页号）必须一路带下去**。
出处回看是二期/三期能力，页号丢了只能重跑全部加工（AGENTS.md §6）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

# 解析器版本号写进 file_parses.parser_version。改了解析逻辑要 bump，
# 否则「保留原始解析结果换模型重试」会混进不同口径的数据。
# v2（C-1/C-2）：TextBlock 带真实 bbox / block_no，多栏页按视觉行顺序还原。
PARSER_VERSION = "2"


@dataclass(frozen=True)
class Line:
    """一行原始文本 + 它在页面上的位置。

    ``top`` / ``height`` 目前仍是默认值：pypdf 的 ``extract_text`` 不返回坐标，
    真正的坐标由 pypdfium2 在块级补（见 :func:`app.parse.pdf._attach_bboxes`）。
    行级坐标留作后续精修的钩子，当前下游不依赖它。
    """

    text: str
    top: float = 0.0
    height: float = 0.0
    bbox: tuple[float, float, float, float] | None = None


@dataclass
class TextBlock:
    """一段连续文本，尚未判定中英。

    ``page`` 是 0 起页号 —— 二期出处回看的唯一依据，**不可省略**。
    """

    text: str
    page: int
    order: int = 0
    kind: str = "body"  # body | title | note | watermark
    #: 块内语言判别结果，⑤ 之后才有意义
    zh_ratio: float = 0.0
    #: 页内版面块序号（0 起，按版面位置排序）。供出处回看定位到具体块。
    #: 与 ``order``（文档级序号）不同：block_no 只在单页内稠密。
    block_no: int | None = None
    #: 真实版面坐标 (left, bottom, right, top)，PDF 画布单位（原点左下）。
    #: 由 pypdfium2 在解析末尾按块文本反查填入；定位不到就留 None，
    #: 宁可没有坐标也不要错坐标（同 A-1 引文定位纪律）。
    bbox: tuple[float, float, float, float] | None = None

    @property
    def is_chinese(self) -> bool:
        return self.zh_ratio >= LANG_ZH_THRESHOLD

    @property
    def is_english(self) -> bool:
        return self.zh_ratio < LANG_ZH_THRESHOLD


@dataclass
class ParsedDoc:
    """一个文件的解析产物。

    ``pages_json`` 落库到 ``file_parses``（文档 §7 流程 2：全部失败时保留原始
    解析结果换模型重试）。页号信息在这里，不能丢。
    """

    channel: str  # text | vision
    page_count: int
    blocks: list[TextBlock] = field(default_factory=list)
    parser_version: str = PARSER_VERSION
    warnings: list[str] = field(default_factory=list)
    #: 视觉通道产物：每页图片的相对路径（扫描件 OCR 用）
    page_images: list[str] = field(default_factory=list)

    def to_pages_json(self) -> list[dict]:
        """落库形状：按页聚合，便于二期按页回看。

        v2 起带 ``block_no`` / ``bbox``：旧 v1 数据没有这两个键，下游读取时
        按「缺字段 = 无坐标」处理即可（JSON 里 key 不存在等价于 None）。
        """
        by_page: dict[int, list[dict]] = {}
        for b in self.blocks:
            item = {
                "order": b.order,
                "kind": b.kind,
                "text": b.text,
                "zh_ratio": round(b.zh_ratio, 4),
            }
            if b.block_no is not None:
                item["block_no"] = b.block_no
            if b.bbox is not None:
                item["bbox"] = list(b.bbox)
            by_page.setdefault(b.page, []).append(item)
        return [{"page": p, "blocks": by_page[p]} for p in sorted(by_page)]

    def raw_text(self) -> str:
        return "\n".join(b.text for b in self.blocks if b.kind != "watermark")


# ④语言判别阈值：zh_ratio < 0.3 判为英文（AGENTS.md §6）
LANG_ZH_THRESHOLD = 0.3


class ParseError(Exception):
    """解析失败。``kind`` 对应 ErrorCode，客户端据此提示。"""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        self.message = message
        super().__init__(message)


class Parser(ABC):
    """一个文件类型对应一个解析器。"""

    name: str
    #: 支持的扩展名（含点，小写）
    extensions: tuple[str, ...]
    #: 版面/清洗规则版本。②页级清洗、③结构识别、⑤分段任一处规则改动都要
    #: **手动 +1** —— ``file_parses.parser_version`` 靠它区分历史解析结果。
    #: 没有版本号就没法判断"重跑结果变了"是规则变了还是文件变了。
    #: 与模块级 ``PARSER_VERSION`` 同源：test_jobs 用 ``Parser.version`` 断言
    #: 落库版本号，两处必须一致（C-4 bump 时曾漏改这里导致 1 项失败）。
    version: str = PARSER_VERSION

    @abstractmethod
    def parse(self, path: Path) -> ParsedDoc:
        """解析文件。失败抛 ``ParseError``，不要抛裸异常。"""
