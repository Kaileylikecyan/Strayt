"""F11 图谱抽取：把一篇正文提炼成知识点（节点）与关联（边）。

沿用背诵管线 ⑥ 通道 A 的两条纪律：

1. **文本一律从原文取，模型碰不到正文。** 对齐让模型只输出编号；这里让模型
   输出知识点名、概要、关联依据与**逐字引文**（quote）。引文是可判的 ——
   程序拿它去原文里核对（空白折叠归一化），找不到就是编造，直接弃掉这个节点，
   不依赖模型听话。概要/名称/关联依据虽然由模型生成，但提示词只给这份材料，
   且名称与概要都有长度守卫，超大输出不会把 200 字的 ``nodes.name`` 列打爆
   （和 ADR-0001 同一类隐患，这次在入门处就挡住）。

2. **坏 JSON 要带回错误重问，解析和调用必须在同一个循环里。** 早期版本把
   解析丢到重试循环外，模型输出坏 JSON 时「带上次错误重新问」成了死代码。
   解析失败是格式问题，回传错误通常一次就能修好。

字段长度守卫是对「LLM 输出无界」这一事实的防御：模型名字超长、概要超长、
分类名超长都很常见（尤其新模型话痨时），直接在库里炸 ``DataError``（1406）
不如在抽取器里截断并留告警 —— 加工任务不该因为模型啰嗦一个词就整套失败。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.llm.base import (
    BudgetExceeded,
    ChatMessage,
    ChatResult,
    ImagePart,
    LLMError,
    LLMProvider,
    Usage,
)
from app.llm.pricing import estimate_cost, estimate_tokens_messages
from app.parse.base import TextBlock

#: 一篇正文最多抽几个知识点。一般资料一篇 3~15 个足够，给 40 是防御模型话痨。
MAX_NODES_PER_UNIT = 40
#: 名称/分类名/概要/引文/关联依据的长度上限。对应 ``nodes.name``(200)、
#: ``categories.name``(120) 两类 NOT NULL 有长度列，其余都是 TEXT 列
#: （超长只影响体验，不炸库）。超长统一**截断 + 告警**，不静默丢弃。
MAX_NAME_CHARS = 200
MAX_CATEGORY_CHARS = 120
MAX_SUMMARY_CHARS = 600
MAX_QUOTE_CHARS = 800
MAX_REASON_CHARS = 200
#: 一段材料最多送多少段给模型。超过就截断，防止长文直接撑爆上下文。
MAX_PARAGRAPHS_PER_PROMPT = 120
#: 报解析错时重试几次（第二次会把上次的错误一起告诉模型）
MAX_RETRIES = 1
#: 视觉调用前的粗估：一张 2000px 以内的图片约按 1.2k prompt token 计。
#: 只用于 F8 预算熔断，真实用量以服务商返回的 ``usage`` 为准。
IMAGE_TOKEN_ESTIMATE = 1200

_SYSTEM = """你是知识图谱抽取器。用户给你某学习材料的一篇正文（中文为主），\
你的唯一任务是从这篇正文里抽取知识点，并建立知识点之间的关联。

只输出一个 JSON 对象，**顶层键名必须恰好是 categories 和 nodes**（不要改成 \
knowledge_points 等别的名字，不要增删顶层键）：

{
  "categories": ["本篇章/节名"],
  "nodes": [
    {
      "name": "知识点名",
      "category_index": 0,
      "weight": 2,
      "summary": "用 1~2 句概括，仅基于材料原文",
      "quote": "材料里逐字照抄的原句（含标点）",
      "links": [{"index": 1, "reason": "为什么与第 1 个知识点相关（来自材料）"}]
    }
  ]
}

硬性要求：
1. 只使用给定材料的内容。材料里没有的信息一律不写；不确定宁可少抽也不要编造。
2. 每个知识点：
   - name：知识点名，8~20 个字，要有信息量（不要长句、不要带标题编号）；
   - category_index：该知识点所属一级分类在本篇 categories 列表中的下标（从 0 起）；
   - weight：重要度 1~3，3 最重要，材料重点讲的就给高重要度；
   - summary：用 1~2 句概括这个知识点，必须仅基于材料原文；
   - quote：材料里支撑这个知识点的原句，必须逐字照抄材料原文（含标点符号），\
不得改写、拼接或翻译；
   - links：与这个知识点相关的其他知识点，用 index 指本列表里的其他知识点，\
每一条给一个 reason（依据，一句话说明为什么相关，也必须来自材料上下文）。
3. categories 数组：一篇正文通常正好 1 个分类（本篇的章/节名）；只有材料在本篇内\
确实有可明确划分的子主题时，才可以给出多个。数组内名称必须唯一。
4. JSON 字符串内的引号等特殊字符要正确转义：**引文里若出现英文半角双引号 " ，在 JSON \
里必须写成 \\"**（材料原文经 OCR 常有这种残缺引号，直接照抄会把 JSON 打坏）；不要写 \
注释、尾随逗号，不要任何解释、前言或代码块以外的文字。"""

_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S)

_SYSTEM_VISION = """你是知识图谱抽取器。用户给你一张学习资料图片（可能是思维导图、\
讲义截图、扫描页或手写笔记）。请先识别图片中的文字与层级结构，再从**图片里实际\
存在的内容**抽取知识点并建立关联。

只输出一个 JSON 对象，**顶层键名必须恰好是 categories 和 nodes**（不要改成 \
knowledge_points 等别的名字，不要增删顶层键）：

{
  "categories": ["本图的主主题"],
  "nodes": [
    {
      "name": "知识点名",
      "category_index": 0,
      "weight": 2,
      "summary": "用 1~2 句概括，仅基于图片内容",
      "quote": "图片中支撑该知识点的原文（逐字抄录，含标点）",
      "links": [{"index": 1, "reason": "为什么与第 1 个知识点相关（来自图片中的连线/层级）"}]
    }
  ]
}

硬性要求：
1. 只使用图片里能看清的内容。看不清、被裁切或无法辨认的部分不要猜；\
宁可少抽几个知识点，也不要编造。
2. 每个知识点：
   - name：知识点名，8~20 个字，要有信息量（不要长句、不要带标题编号）；
   - category_index：所属一级分类在本图 categories 列表中的下标（从 0 起）；
   - weight：重要度 1~3，3 最重要，图中中心/主干节点给高重要度；
   - summary：1~2 句概括，必须仅基于图片内容；
   - quote：图片里支撑这个知识点的原句，逐字抄录（包括标点），不要改写或翻译；
   - links：与这个知识点相关的其他知识点，用 index 指本列表里的其他知识点，\
优先沿图中的连线/从属关系建立；每一条给一句依据。
3. categories：一张图通常 1 个分类（图的中心主题）；只有图中确实有清晰并列\
主题时才给多个。数组内名称必须唯一。
4. JSON 字符串里的英文半角双引号必须转义成 \\"；不要写注释、尾随逗号，\
不要任何解释、前言或代码块以外的文字。"""


class _Spend:
    """可累加的 token 计数器。``Usage`` 是 frozen，累加走它，最后一次性封存。"""

    __slots__ = ("completion", "prompt")

    def __init__(self) -> None:
        self.prompt = 0
        self.completion = 0

    def add(self, u: Usage) -> None:
        self.prompt += u.prompt_tokens
        self.completion += u.completion_tokens

    def to_usage(self) -> Usage:
        return Usage(prompt_tokens=self.prompt, completion_tokens=self.completion)


class GraphError(Exception):
    """抽取失败。``kind`` 供上层映射成 ``failed_units`` 的 reason。"""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        self.message = message
        super().__init__(message)


@dataclass
class GraphNodeDraft:
    """一个待预览的知识点。``links`` 是 ``(本列表下标, 关联依据)`` 列表。"""

    name: str
    weight: int
    category_index: int
    summary: str
    quote: str
    links: list[tuple[int, str]] = field(default_factory=list)
    #: 引文在本篇里命中的坐标（0 起页号 / 0 起版面块序号）。没有文本层
    #: （视觉通道）或引文跨块无法定位时为 None，前端据此降级显示篇级页号。
    loc_page: int | None = None
    loc_para: int | None = None

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "weight": self.weight,
            "category_index": self.category_index,
            "summary": self.summary,
            "quote": self.quote,
            "links": [{"index": i, "reason": r} for i, r in self.links],
            "loc_page": self.loc_page,
            "loc_para": self.loc_para,
        }

    @classmethod
    def from_dict(cls, data: dict) -> GraphNodeDraft:
        links = [
            (int(e["index"]), str(e.get("reason", "")))
            for e in data.get("links", [])
            if isinstance(e, dict) and e.get("index") is not None
        ]
        return cls(
            name=str(data.get("name", "")),
            weight=int(data.get("weight", 2)),
            category_index=int(data.get("category_index", 0)),
            summary=str(data.get("summary", "")),
            quote=str(data.get("quote", "")),
            links=links,
            # 旧草稿没有这两个键：留 None，预览与确认照常走，只是没有块级定位。
            loc_page=_opt_int(data.get("loc_page")),
            loc_para=_opt_int(data.get("loc_para")),
        )


@dataclass
class GraphUnit:
    """一篇正文的抽取产物。``nodes`` 内的 ``category_index`` 是**本篇内**坐标。"""

    title: str
    loc_page: int
    categories: list[str]
    nodes: list[GraphNodeDraft]
    warnings: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "loc_page": self.loc_page,
            "categories": list(self.categories),
            "nodes": [n.to_dict() for n in self.nodes],
            "warnings": list(self.warnings),
            "usage": {
                "prompt_tokens": self.usage.prompt_tokens,
                "completion_tokens": self.usage.completion_tokens,
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> GraphUnit:
        return cls(
            title=str(data.get("title", "")),
            loc_page=int(data.get("loc_page", 0)),
            categories=[str(c) for c in data.get("categories", [])],
            nodes=[
                GraphNodeDraft.from_dict(n) for n in data.get("nodes", []) if isinstance(n, dict)
            ],
            warnings=[str(w) for w in data.get("warnings", [])],
            usage=Usage(
                prompt_tokens=int(data.get("usage", {}).get("prompt_tokens", 0)),
                completion_tokens=int(data.get("usage", {}).get("completion_tokens", 0)),
            ),
        )


class GraphExtractor:
    """一家的咨询调用封装。``budget_cny`` 为 0 表示不限制。"""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        budget_cny: float = 0.0,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        self.provider = provider
        self.budget_cny = budget_cny
        self.max_retries = max_retries

    async def extract_async(
        self,
        text: str,
        *,
        title: str,
        loc_page: int,
        blocks: list[TextBlock] | None = None,
    ) -> GraphUnit:
        """抽取一篇。失败抛 ``GraphError`` / ``LLMError``。

        ``blocks`` 是 ``text`` 对应的原文本版面块，**只用于引文命中后的坐标
        回填**（页号 / 块序号）；提示词仍然只拼纯文本，模型碰不到坐标。
        不传 ``blocks`` 时行为与旧版一致（篇级 ``loc_page``，段号留空）。
        """
        paragraphs = _split_paragraphs(text)
        if not paragraphs:
            raise GraphError("empty", f"正文为空：{title}")
        prompt = _build_prompt(title, paragraphs)
        self._check_budget(prompt)
        # ``Usage`` 是 frozen 的，重试也要记账（改版后的对齐管线就是这么算的），
        # 累加走可变计数器，最后一次调用成功后再一次性封存。
        spent = _Spend()
        raw = await self._ask_model(prompt, spent)
        data = parse_json(raw.text)
        return _validate(
            data,
            title=title,
            loc_page=loc_page,
            source=text,
            blocks=blocks,
            usage=spent.to_usage(),
        )

    async def extract_image_async(
        self, image: bytes, *, mime: str, title: str, loc_page: int = 0
    ) -> GraphUnit:
        """从一张图片抽取知识点（视觉通道）。

        图片没有可核对的文本层，所以 ``_validate`` 的「引文必须能在原文里找到」
        这一步跳过 —— 引文是模型 OCR 出来的，拿图片字节没法做逐字比对。但引文
        仍要求非空，否则无法给出处。
        """
        if not image:
            raise GraphError("empty_image", f"图片为空：{title}")
        prompt = _build_image_prompt(title)
        self._check_budget(prompt, extra_prompt_tokens=IMAGE_TOKEN_ESTIMATE)
        spent = _Spend()
        raw = await self._ask_model(
            prompt,
            spent,
            image=ImagePart(data=image, mime=mime),
            system=_SYSTEM_VISION,
        )
        data = parse_json(raw.text)
        return _validate(data, title=title, loc_page=loc_page, source=None, usage=spent.to_usage())

    # -- 调用与重试 -------------------------------------------------------
    async def _ask_model(
        self,
        prompt: str,
        spent: _Spend,
        *,
        image: ImagePart | None = None,
        system: str = _SYSTEM,
    ) -> ChatResult:
        last_error: str | None = None
        last_text: str | None = None
        for attempt in range(self.max_retries + 1):
            first = (
                ChatMessage.vision(prompt, [image])
                if image is not None
                else ChatMessage.user(prompt)
            )
            msgs = [ChatMessage.system(system), first]
            # 重问时把**上一次的原始输出**作为 assistant 轮回填，模型才知道自己错在哪。
            # 只给错误文字、不给它上次写了什么，模型会原样再错一遍（真机上复现过：
            # 材料里的英文半角引号没转义，重试两次都在同一位炸）。
            if last_text is not None:
                msgs.append(ChatMessage(role="assistant", content=last_text))
            if last_error is not None:
                if last_text is not None:
                    hint = (
                        f"上一次输出无法解析（{last_error}）。请只输出 JSON 对象；"
                        '字符串里的英文半角双引号必须转义成 \\"，或改用中文引号“”。'
                    )
                else:
                    hint = f"上一次调用失败（{last_error}），请重试，只输出 JSON 对象。"
                msgs.append(ChatMessage.user(hint))
            try:
                res = (
                    await self.provider.chat_vision(msgs)
                    if image is not None
                    else await self.provider.chat(msgs)
                )
            except LLMError as exc:
                transient = exc.kind in ("rate_limited", "provider_error", "network")
                if transient and attempt < self.max_retries:
                    last_error = f"{exc.kind}: {exc.detail}"
                    continue
                raise
            spent.add(res.usage)
            # 解析失败是格式问题：把**真实错误**连同上次输出回给模型，通常一次就能修好。
            # 解析和重试必须在同一个循环里，否则这条路径就是死代码。
            try:
                parse_json(res.text)
            except GraphError as exc:
                if attempt >= self.max_retries:
                    raise
                last_error = exc.message
                last_text = res.text
                continue
            return res
        raise GraphError("llm_failed", f"重试 {self.max_retries} 次仍失败：{last_error}")

    def _check_budget(self, prompt: str, *, extra_prompt_tokens: int = 0) -> None:
        """F8：超预估上限就中断，不烧额度。"""
        if self.budget_cny <= 0:
            return
        est = estimate_tokens_messages(prompt, expected_output_chars=2000) + extra_prompt_tokens
        est_cost = estimate_cost(self.provider.name, self.provider.model, est, max(1, 2000 // 2))
        if est_cost.total_cny > self.budget_cny:
            raise BudgetExceeded(
                "budget",
                f"预估花费 {est_cost.total_cny:.4f} 元，超过上限 {self.budget_cny:.4f} 元",
            )


def _split_paragraphs(text: str) -> list[str]:
    """段级切分。先按空行，块内再补一刀。与 ⑤ 保持同一套切分口径。"""
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _build_prompt(title: str, paragraphs: list[str]) -> str:
    if len(paragraphs) > MAX_PARAGRAPHS_PER_PROMPT:
        paragraphs = paragraphs[:MAX_PARAGRAPHS_PER_PROMPT]
    lines = "\n".join(f"[{i}] {p}" for i, p in enumerate(paragraphs))
    return f"标题：{title}\n\n正文（共 {len(paragraphs)} 段）：\n{lines}"


def _build_image_prompt(title: str) -> str:
    return f"标题：{title}\n\n请阅读附图，识别其中的文字与层级结构，按系统要求抽取知识点。"


#: 中文引号、全角标点、空格都归一化，做引文核对时用；折叠空白是第一步，
#: 全角/半角差异是第二步，两层都不命中才判为「原文里找不到」。
_PUNCT = str.maketrans(
    {
        "，": ",",
        "。": ".",
        "！": "!",
        "？": "?",
        "：": ":",
        "；": ";",
        "（": "(",
        "）": ")",
        "“": '"',
        "”": '"',
        "　": " ",
        "—": "-",
        "…": "...",
    }
)


def _fold_ws(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _fold_all(s: str) -> str:
    return _fold_ws(s).translate(_PUNCT)


def _validate(
    data: dict,
    *,
    title: str,
    loc_page: int,
    source: str | None,
    usage: Usage,
    blocks: list[TextBlock] | None = None,
) -> GraphUnit:
    """把模型 JSON 校验成 ``GraphUnit``。

    校验是**放映灯**：逐字引文必须能在原文里找到；找不到的节点丢弃并留告警。
    ``source=None`` 表示视觉抽取（图片没有可核对的文本层），此时只要求引文
    非空，不做逐字比对。

    ``blocks`` 只在核对**通过后**用来回填坐标：命中哪一块就记哪一块的页号与
    块序号；定位不到就退回篇级 ``loc_page``、段号留空。它不改变任何节点
    的取舍 —— 绝不为「凑到坐标」放宽引文核对（RTM 缺口 2 的教训）。

    返回节点数可能少于模型给的，也可能为 0 —— 上层（加工任务）据此走
    「节点全丢 → 本篇失败可续跑」。
    """
    warnings: list[str] = []
    categories, cat_warns = _normalize_categories(data.get("categories"))
    warnings.extend(cat_warns)

    raw_nodes = data.get("nodes")
    if not isinstance(raw_nodes, list):
        # 兜底：模型偶尔把顶层键写成别的名字（真实 LLM 上撞到过 knowledge_points）。
        # 提示词已明确要求 nodes，这里再容错一次，别白跑一篇。
        for alt in ("knowledge_points", "knowledgePoints", "points", "items"):
            if isinstance(data.get(alt), list):
                raw_nodes = data[alt]
                break
        else:
            raw_nodes = []
    # 第一遍：建「可用节点」。links 引的是**模型给的原始序号**，而节点经过丢弃后
    # 序号会变 —— 所以先把每个可用节点的原始下标记下来，第二遍按 raw→final 映射
    # 翻译关联，落到被丢弃节点上的关联一并丢弃。
    nodes: list[GraphNodeDraft] = []
    raw_to_final: dict[int, int] = {}
    dropped: list[str] = []
    for raw_idx, item in enumerate(raw_nodes):
        if not isinstance(item, dict):
            dropped.append(f"#{raw_idx} 不是对象")
            continue
        name = (item.get("name") or "").strip()
        if not name:
            dropped.append(f"#{raw_idx} 缺名称")
            continue
        if len(name) > MAX_NAME_CHARS:
            warnings.append(f"节点「{name[:20]}…」名称超长，截断为 {MAX_NAME_CHARS} 字")
            name = name[:MAX_NAME_CHARS]

        summary = (item.get("summary") or "").strip()
        if not summary:
            dropped.append(f"#{raw_idx}「{name[:20]}」缺概要")
            continue
        if len(summary) > MAX_SUMMARY_CHARS:
            warnings.append(f"「{name[:20]}」概要超长，截断为 {MAX_SUMMARY_CHARS} 字")
            summary = summary[:MAX_SUMMARY_CHARS]

        quote = (item.get("quote") or "").strip()
        if not quote:
            dropped.append(f"#{raw_idx}「{name[:20]}」缺引文")
            continue
        if source is not None and not _in_source(quote, source):
            warnings.append(f"「{name[:20]}」的引文未能在原文中找到，已弃掉该节点")
            dropped.append(f"#{raw_idx} 引文对不上原文")
            continue
        hit = _locate_quote(quote, blocks)
        if len(quote) > MAX_QUOTE_CHARS:
            warnings.append(f"「{name[:20]}」引文超长，截断为 {MAX_QUOTE_CHARS} 字")
            quote = quote[:MAX_QUOTE_CHARS]

        weight = _clamp_weight(item.get("weight"))
        cat_idx = item.get("category_index")
        if not isinstance(cat_idx, int) or not (0 <= cat_idx < len(categories)):
            warnings.append(f"「{name[:20]}」的分类下标 {cat_idx!r} 越界，归入第 0 类")
            cat_idx = 0
        raw_to_final[raw_idx] = len(nodes)
        nodes.append(
            GraphNodeDraft(
                name=name,
                weight=weight,
                category_index=cat_idx,
                summary=summary,
                quote=quote,
                loc_page=hit[0] if hit is not None else loc_page,
                loc_para=hit[1] if hit is not None else None,
            )
        )

    # 第二遍：关联。以**原始序号**为坐标系防御，再翻译成 final 序号。
    for raw_idx, item in enumerate(raw_nodes):
        if raw_idx not in raw_to_final:
            continue  # 该原始节点已被丢弃
        fin = raw_to_final[raw_idx]
        links = _clean_links(
            item.get("links"),
            valid_count=len(raw_nodes),
            self_index=raw_idx,
            warnings=warnings,
            name=nodes[fin].name,
        )
        translated: list[tuple[int, str]] = []
        for target_raw, reason in links:
            target_final = raw_to_final.get(target_raw)
            if target_final is None:
                continue  # 关联的节点已被丢弃
            translated.append((target_final, reason))
        nodes[fin].links = translated
    if dropped:
        warnings.append(f"共丢弃 {len(dropped)} 个不可用的知识点：{'；'.join(dropped[:8])}")
    return GraphUnit(
        title=title,
        loc_page=loc_page,
        categories=categories,
        nodes=nodes,
        warnings=warnings,
        usage=usage,
    )


def _normalize_categories(raw: Any) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    if not isinstance(raw, list):
        return ["未分类"], [*warnings, "模型未给出分类，回退为「未分类」"]
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = (item.get("name") if isinstance(item, dict) else str(item)).strip()
        if not name:
            continue
        if name in seen:
            warnings.append(f"分类「{name}」重复，已去重")
            continue
        seen.add(name)
        if len(name) > MAX_CATEGORY_CHARS:
            warnings.append(f"分类「{name[:20]}…」超长，截断为 {MAX_CATEGORY_CHARS} 字")
            name = name[:MAX_CATEGORY_CHARS]
        out.append(name)
    if not out:
        warnings.append("模型未给出可用分类，回退为「未分类」")
        return ["未分类"], warnings
    return out, warnings


def _clamp_weight(v: Any) -> int:
    try:
        w = int(v)
    except (TypeError, ValueError):
        return 2
    return 2 if w not in (1, 3) else w


def _opt_int(v: Any) -> int | None:
    """草稿里的可选坐标：缺失/坏值退化为 None，不能让旧草稿打不开。"""
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _clean_links(
    raw: Any,
    *,
    valid_count: int,
    self_index: int,
    warnings: list[str],
    name: str,
) -> list[tuple[int, str]]:
    if not isinstance(raw, list):
        return []
    out: list[tuple[int, str]] = []
    seen: set[int] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        idx = item.get("index")
        if not isinstance(idx, int) or not (0 <= idx < valid_count) or idx == self_index:
            warnings.append(f"「{name[:20]}」的第 {i} 条关联下标无效，已丢弃")
            continue
        if idx in seen:
            continue
        seen.add(idx)
        reason = (item.get("reason") or "").strip()
        if not reason:
            warnings.append(f"「{name[:20]}」第 {i} 条关联缺依据，已丢弃")
            continue
        if len(reason) > MAX_REASON_CHARS:
            reason = reason[:MAX_REASON_CHARS]
        out.append((idx, reason))
    return out


def _in_source(quote: str, source: str) -> bool:
    src = _fold_ws(source)
    if _fold_ws(quote) in src:
        return True
    return _fold_all(quote) in _fold_all(source)


def _locate_quote(quote: str, blocks: list[TextBlock] | None) -> tuple[int, int] | None:
    """引文命中的 ``(页号, 块序号)``，都是 0 起；找不到返回 None。

    逐块折叠再拼接，同时维护「折叠后每个字符属于哪一块」的映射：既保留
    ``_fold_all`` 的全角/半角归一化（OCR 引文常靠这层才对得上），又能把
    跨块的引文归到**起始块**。宁可返回 None 降级成篇级页号，也不猜坐标。
    """
    if not blocks:
        return None
    for fold in (_fold_ws, _fold_all):
        needle = fold(quote)
        if not needle:
            continue
        parts: list[str] = []
        owner: list[int] = []
        for i, b in enumerate(blocks):
            folded = fold(b.text)
            parts.append(folded)
            owner.extend([i] * len(folded))
        pos = "".join(parts).find(needle)
        if pos >= 0 and pos < len(owner):
            idx = owner[pos]
            return blocks[idx].page, idx
    return None


#: 包 JSON 的 fenced block、前后解释文字都兼容。
def parse_json(raw: str) -> dict:
    """从模型输出里抠出 JSON 并做基本形状校验。"""
    text = raw.strip()
    m = _FENCE.search(text)
    if m:
        text = m.group(1).strip()
    lo, hi = text.find("{"), text.rfind("}")
    if lo < 0 or hi <= lo:
        raise GraphError("llm_bad_json", f"输出里找不到 JSON 对象：{raw[:120]!r}")
    text = text[lo : hi + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GraphError("llm_bad_json", f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise GraphError("llm_bad_json", "顶层不是对象")
    return data


__all__ = [
    "MAX_NODES_PER_UNIT",
    "GraphError",
    "GraphExtractor",
    "GraphNodeDraft",
    "GraphUnit",
    "parse_json",
]
