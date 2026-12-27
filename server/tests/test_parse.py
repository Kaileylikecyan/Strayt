"""解析层测试（①版面提取 ②清洗 ③结构 ④语言 ⑤切段）。

设计取向：**结构识别与切段用合成输入测**（不依赖 PDF、不受版式变动影响），
只有混合提取那一步才用真实样板 PDF（本地文件，已被 .gitignore 排除，
缺失时 skip 而不是 fail —— CI 上没有这个文件）。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import ClassVar

import pytest
from app.parse import blocks as B
from app.parse.base import Line, ParseError, TextBlock
from app.parse.clean import (
    clean_group,
    is_junk_line,
    looks_like_page_no,
    looks_like_watermark,
)
from app.parse.lang import (
    QUALITY_EN_MAX,
    QUALITY_ZH_MIN,
    cjk_ratio,
    classify,
    zh_ratio,
)

FIXTURE_PDF = Path(__file__).resolve().parents[1] / "fixtures" / "daoyouci.pdf"
FIXTURE_REF = Path(__file__).resolve().parents[1] / "fixtures" / "daoyouci_reference.json"


# --------------------------------------------------------------------------
# ④ 语言判别
# --------------------------------------------------------------------------
class TestLang:
    def test_纯中文(self):
        assert zh_ratio("欢迎来到繁华璀璨的上海。") > 0.9

    def test_纯英文(self):
        assert zh_ratio("Welcome to the bustling and brilliant Shanghai.") < 0.1

    def test_分母不含数字标点(self):
        """页码/年份大量出现，计入分母会把纯中文块误判成英文。"""
        a = zh_ratio("上海概况")
        b = zh_ratio("上海概况 2024年，第 5 页，共 50 页")
        assert abs(a - b) < 0.05

    def test_英文里混一个汉字仍判英文(self):
        assert classify("Thank you all! 谢谢") == "en"

    def test_空串(self):
        assert zh_ratio("") == 0.0

    @pytest.mark.parametrize(
        ("text", "want"),
        [
            ("大家好，欢迎来到上海！", "zh"),
            ("Dear tourists and friends, hello everyone!", "en"),
        ],
    )
    def test_classify(self, text, want):
        assert classify(text) == want

    def test_cjk_ratio_口径含标点(self):
        """⑦ 自检口径分母含标点，能抓到「中文字段里混进大段英文」。"""
        assert cjk_ratio("大家好。") == 1.0
        assert cjk_ratio("Hello world") == 0.0
        assert 0 < cjk_ratio("大家好 Hello") < 0.5


# --------------------------------------------------------------------------
# ② 页级清洗
# --------------------------------------------------------------------------
class TestClean:
    @pytest.mark.parametrize(
        "text",
        [
            "第 5 页，共 50 页",
            "第5页，共50页",
            "第 12 页",
            "第 12 页 / 共 50 页",
            "Page 5 of 50",
            "PAGE 5",
            "5",
            "- 5 -",
        ],
    )
    def test_页码(self, text):
        assert looks_like_page_no(text)

    def test_正文里的数字不是页码(self):
        assert not looks_like_page_no("2024年 上海接待 5000 万人次")

    def test_水印(self):
        assert looks_like_watermark("gzh/xhs找到我：英语导游证看 Ellie")
        assert looks_like_watermark("公众号：某某资料")

    def test_正文弱标记不算水印(self):
        """导游词正文里「欢迎关注」很常见，误删正文比留水印更糟。"""
        assert not looks_like_watermark("感谢您的关注，欢迎下次再来！")

    def test_组内逐行剔除(self):
        g = [Line("gzh/xhs找到我：X"), Line("正文第一行"), Line("第 5 页，共 50 页")]
        out, reasons = clean_group(g, edge=True)
        assert [x.text for x in out] == ["正文第一行"]
        assert "page_no" in reasons and "watermark" in reasons

    def test_非边缘组保留疑似水印(self):
        g = [Line("正文里提到 gzh 账号")]
        out, reasons = clean_group(g, edge=False)
        assert len(out) == 1 and not reasons

    def test_全组是垃圾则清空(self):
        out, _ = clean_group([Line("第 5 页，共 50 页")], edge=True)
        assert out == []

    def test_空行是噪声(self):
        assert is_junk_line("   ") == "noise"
        assert is_junk_line("——") == "noise"


# --------------------------------------------------------------------------
# ③ 结构识别
# --------------------------------------------------------------------------
def _blocks(*rows: tuple[str, int]) -> list[TextBlock]:
    """把 ``(行, 页)`` 组装成块。"""
    out = []
    for i, (text, page) in enumerate(rows):
        out.append(TextBlock(text=text, page=page, order=i))
    return out


SAMPLE = [
    ("上海市导游资格证考试（英语导游词参考）", 0),
    ("省情范文", 0),
    ("（1）上海概况讲解（1 题，20 题）。包括上海的城市定位、地理环境。", 0),
    ("范文（一）", 0),
    ("亲爱的游客朋友们，大家好！欢迎来到上海。", 0),
    ("希望您玩得开心，谢谢大家！", 1),
    ("Dear tourists and friends, hello everyone! Welcome to Shanghai.", 1),
    ("Enjoy your stay. Thank you all!", 2),
    ("范文（二）", 2),
    ("亲爱的游客朋友们，大家好！上海欢迎您。", 2),
    ("祝您旅途愉快，谢谢大家！", 3),
    ("Dear tourists and friends, hello everyone! Shanghai welcomes you.", 3),
    ("Have a nice trip. Thank you all!", 3),
]


class TestStructure:
    def test_认考区与范文(self):
        st = B.scan(_blocks(*SAMPLE))
        assert st.areas == ["上海概况"]
        assert sum(1 for s in st.sections if s.kind == "piece") == 2

    def test_中英各一段且不串味(self):
        pieces = B.to_pieces(B.scan(_blocks(*SAMPLE)))
        assert len(pieces) == 2
        for p in pieces:
            assert cjk_ratio(p.zh) >= QUALITY_ZH_MIN, p.zh
            assert cjk_ratio(p.en) <= QUALITY_EN_MAX, p.en

    def test_标题不套壳(self):
        pieces = B.to_pieces(B.scan(_blocks(*SAMPLE)))
        assert pieces[0].title == "上海概况·范文（一）"
        assert "范文（范文" not in pieces[0].title

    def test_页号随段落落定(self):
        """loc_page 是二期出处回看的唯一依据，必须跟着正文走。"""
        st = B.scan(_blocks(*SAMPLE))
        zh = [s for s in st.sections if s.kind == "body_zh"]
        en = [s for s in st.sections if s.kind == "body_en"]
        assert zh[0].page == 0
        assert en[0].page == 1

    def test_考区归属不串到下一篇(self):
        """area 在 flush 之前就会被改掉，必须用范文开始时锁定的考区。"""
        rows = [
            ("（1）上海概况讲解（1 题，20 题）。包括。", 0),
            ("范文（一）", 0),
            ("大家好，谢谢大家！", 0),
            ("Dear all, thank you all!", 0),
            ("（1）外滩游览区主要景点：黄浦江。", 1),
            ("范文（一）", 1),
            ("大家好，欢迎来外滩，谢谢大家！", 1),
            ("Dear all, thank you all!", 1),
        ]
        pieces = B.to_pieces(B.scan(_blocks(*rows)))
        assert [p.area_title for p in pieces] == ["上海概况", "外滩"]
        assert pieces[1].title == "外滩·范文（一）"

    def test_区域小标题也是考区边界(self):
        st = B.scan(_blocks(*SAMPLE, ("（1）外滩游览区主要景点：黄浦江。", 3)))
        assert "外滩" in st.areas

    def test_终止符后紧跟标题的行(self):
        """实测存在 `Thank you all!（1）外滩游览区…` 这种挤在一行的排版。"""
        rows = [
            ("范文（一）", 0),
            ("大家好，谢谢大家！", 0),
            ("Dear all, thank you all!（1）外滩游览区主要景点：黄浦江。", 1),
        ]
        st = B.scan(_blocks(*rows))
        areas = [s.text for s in st.sections if s.kind == "area"]
        assert areas == ["外滩"]
        # 英文正文不能吞掉考区标题
        en = [s for s in st.sections if s.kind == "body_en"]
        assert en and "主要景点" not in en[0].text

    def test_范文标题不认正文里的范文二字(self):
        rows = [("今天我们来学一篇范文（一）的写法。", 0)]
        st = B.scan(_blocks(*rows))
        assert not [s for s in st.sections if s.kind == "piece"]

    def test_无终止符记warning(self):
        rows = [("范文（一）", 0), ("正文一直没有结束。", 0)]
        st = B.scan(_blocks(*rows))
        assert st.warnings

    def test_区域名清洗(self):
        assert B._zone_title("（1）外滩游览区主要景点：黄浦江。", B.DEFAULT_RULES) == "外滩"
        assert B._zone_title("（二）玉佛寺游览区主要景点：天王殿。", B.DEFAULT_RULES) == "玉佛寺"


# --------------------------------------------------------------------------
# ⑤ 段落切分
# --------------------------------------------------------------------------
class TestSegments:
    def test_按空行切(self):
        got = B.split_segments("第一段。\n\n第二段。")
        assert got == ["第一段。", "第二段。"]

    def test_硬换行不切(self):
        """样板段落内是硬换行，段内不能被切碎。"""
        got = B.split_segments("第一行内容\n第二行内容")
        assert got == ["第一行内容第二行内容"]

    def test_长句按句末标点细分(self):
        body = "第一句话内容足够长了所以会在这里断开。第二句话同样足够长所以也会断开。"
        got = B.split_segments(body)
        assert len(got) == 2

    def test_空输入(self):
        assert B.split_segments("   \n\n ") == []


# --------------------------------------------------------------------------
# ⑤b 版面块归属（ADR-0012：背诵舱「按段」粒度的数据来源）
# --------------------------------------------------------------------------
class TestBlockAttribution:
    """块序号是「按段」能不能用起来的唯一前提。

    这里全部用合成输入测：不依赖 PDF 版式，且能把边界情况穷举出来
    （块表长度对不上、匹配不上、没有块表），这些在真实样板里几乎撞不到，
    撞到了却是静默的错分组。
    """

    def test_逐字符块表覆盖规范化后的文本(self):
        raw = "第一行内容\n第二行内容"
        got = B._block_map(raw, [7, 9], raw)
        # 规范化后 10 个字符：前 5 个属块 7、后 5 个属块 9
        assert len(got) == len(B.norm_text(raw)) == 10
        assert got == [7] * 5 + [9] * 5

    def test_剥掉首尾客套话后偏移能自愈(self):
        """``_trim_markers`` 只删首尾，块号必须跟着内容走而不是停在 0。"""
        raw = "谢谢大家！后面还有内容"
        trimmed = raw[len("谢谢大家！") :]
        got = B._block_map(raw, [3], trimmed)
        assert set(got) == {3}
        assert len(got) == len(B.norm_text(trimmed))

    def test_行数与块号数对不上就整体放弃(self):
        """宁可没有块号，也不要错位的块号 —— 错的会让「按段」聚出错误的组。"""
        got = B._block_map("一二三\n四五六", [1], "一二三四五六")
        assert got == [-1] * 6

    def test_句归属到块(self):
        body = "第一句话。第二句话。第三句话。"
        segs = B.split_segments(body)
        blocks = [0] * len(B.norm_text(segs[0]))
        blocks += [1] * (len(B.norm_text(segs[1])) + len(B.norm_text(segs[2])))
        got = B.attribute_blocks(segs, body, blocks)
        assert got == [0, 1, 1]

    def test_句归属单调不回退(self):
        body = "第一句话。第二句话。第三句话。第四句话。"
        segs = B.split_segments(body)
        n = [len(B.norm_text(s)) for s in segs]
        blocks = [0] * n[0] + [1] * n[1] + [2] * (n[2] + n[3])
        got = B.attribute_blocks(segs, body, blocks)
        assert got == sorted(got), "块号必须单调，否则版面上靠后的句子会跑回前面的段"

    def test_没有块表时全给None(self):
        """存量篇目的处境：客户端据此降级为按句，而不是给一个假的分组。"""
        segs = B.split_segments("第一句话。第二句话。")
        assert B.attribute_blocks(segs, "第一句话。第二句话。", None) == [None, None]

    def test_块表长度不符时全给None(self):
        segs = B.split_segments("第一句话。第二句话。")
        assert B.attribute_blocks(segs, "第一句话。第二句话。", [0]) == [None, None]

    def test_匹配不上时给None而不是猜(self):
        body = "第一句话。第二句话。"
        segs = ["根本不在原文里出现过的一段话"]
        assert B.attribute_blocks(segs, body, [0] * len(B.norm_text(body))) == [None]

    def test_规范化后可首尾相接(self):
        """``_chain_maps`` 依赖的不变式：分隔符是空白时，两种拼法等价。"""
        parts = ["甲 乙", "丙丁"]
        joined = B.norm_text("\n\n".join(parts))
        # "甲 乙" 规范化后 2 字 → 块表 2 项；"丙丁" → 2 项
        chained = B._chain_maps([[0, 1], [2, 3]])
        assert len(chained) == len(joined) == 4
        assert joined == "甲乙丙丁"

    def test_链式拼接遇到空表就整体放弃(self):
        """空段没块身份时，合并出来的篇目也不该有 —— 半个真半个假最没用。"""
        assert B._chain_maps([[0, 1], []]) == []
        assert B._chain_maps([]) == []


@pytest.mark.skipif(not FIXTURE_PDF.exists(), reason="本地样板 PDF 不在（已 gitignore）")
class TestBlockAttributionReal:
    @pytest.fixture(scope="class")
    def pieces(self):
        from app.parse.pdf import PdfParser

        return B.to_pieces(B.scan(PdfParser().parse(FIXTURE_PDF).blocks))

    def test_真实样本每句都拿到块号(self, pieces):
        """样板是用户唯一在用的资料，它拿不到块号就等于功能没上线。"""
        segs = [B.split_segments(p.zh) for p in pieces[:4]]
        got = [
            B.attribute_blocks(s, p.zh, p.zh_blocks) for s, p in zip(segs, pieces[:4], strict=True)
        ]
        for blocks, part_blocks in zip(got, [p.zh_blocks for p in pieces[:4]], strict=True):
            assert part_blocks is not None, "样板 PDF 应能产出块表"
            assert all(b is not None for b in blocks), "有句子拿不到块号"

    def test_真实样本块号单调(self, pieces):
        for p in pieces[:4]:
            segs = B.split_segments(p.zh)
            got = B.attribute_blocks(segs, p.zh, p.zh_blocks)
            known = [b for b in got if b is not None]
            assert known == sorted(known), f"{p.title} 的块号非单调：{known}"

    def test_真实样本块号能把句合成段(self, pieces):
        """块号若与句号一一对应，这列就白存了（等于没分组）。"""
        for p in pieces[:4]:
            segs = B.split_segments(p.zh)
            got = B.attribute_blocks(segs, p.zh, p.zh_blocks)
            units = len({b for b in got if b is not None})
            assert 1 < units < len(segs) / 2, (
                f"{p.title}: {len(segs)} 句只分出 {units} 个块，粒度没意义"
            )


# --------------------------------------------------------------------------
# ① 混合提取（真实样板）
# --------------------------------------------------------------------------
@pytest.mark.skipif(not FIXTURE_PDF.exists(), reason="本地样板 PDF 不在（已 gitignore）")
class TestHybridExtraction:
    @pytest.fixture(scope="class")
    def doc(self):
        from app.parse.pdf import PdfParser

        return PdfParser().parse(FIXTURE_PDF)

    def test_无warning即全组匹配成功(self, doc):
        assert doc.warnings == [], doc.warnings[:3]

    def test_页数不被硬编码(self, doc):
        assert doc.page_count == len(__import__("pypdf").PdfReader(str(FIXTURE_PDF)).pages)

    def test_水印与页码清干净(self, doc):
        t = doc.raw_text()
        assert "gzh" not in t
        assert not re.search(r"第\s*\d+\s*页", t)
        assert "共 50 页" not in t

    def test_英文无粘连与重复空格(self, doc):
        """layout 抽出的英文会重复空格、plain 抽的会粘词；混合后两者都不该有。"""
        for b in doc.blocks:
            if b.zh_ratio >= 0.3:
                continue
            assert not re.search(r"\S  +\S", b.text), b.text[:80]

    def test_结构完整(self, doc):
        st = B.scan(doc.blocks)
        pieces = B.to_pieces(st)
        assert len(st.areas) == 6
        assert len(pieces) == 12
        assert all(p.zh and p.en for p in pieces)

    def test_语言自检全过(self, doc):
        """⑦ 入库前必过的自检：中文字段≈全中文，英文字段≈无中文。"""
        for p in B.to_pieces(B.scan(doc.blocks)):
            assert cjk_ratio(p.zh) >= QUALITY_ZH_MIN, p.title
            assert cjk_ratio(p.en) <= QUALITY_EN_MAX, p.title

    def test_中文正文与参考逐字一致(self, doc):
        import json

        if not FIXTURE_REF.exists():
            pytest.skip("本地参考 JSON 不在（已 gitignore）")
        ref = json.loads(FIXTURE_REF.read_text(encoding="utf-8"))
        pieces = B.to_pieces(B.scan(doc.blocks))
        # 参考是 6 考区 × 2 范文，范文序列与 pieces 顺序一一对应
        want = [re.sub(r"\s+", "", f["zh"]) for e in ref for f in e["fws"]]
        assert len(want) == len(pieces)
        hit = sum(1 for w, p in zip(want, pieces, strict=True) if re.sub(r"\s+", "", p.zh) in w)
        assert hit == 12, f"仅 {hit}/12 篇中文正文与参考逐字一致"


class TestParseError:
    def test_缺文件(self):
        from app.parse.pdf import PdfParser

        with pytest.raises(ParseError) as ei:
            PdfParser().parse(Path("不存在.pdf"))
        assert ei.value.kind == "no_parser"


# --------------------------------------------------------------------------
# ① 纯文本提取（.txt / .md）+ 解析器分发
# --------------------------------------------------------------------------
class TestTxtParser:
    def _write(self, tmp_path: Path, text: str, name: str = "a.txt", enc: str = "utf-8") -> Path:
        p = tmp_path / name
        p.write_bytes(text.encode(enc))
        return p

    def test_按空行切段(self, tmp_path):
        from app.parse.txt import TxtParser

        p = self._write(tmp_path, "第一段\n换行\n\n第二段\n\n\n第三段\n")
        doc = TxtParser().parse(p)
        assert [b.text for b in doc.blocks] == ["第一段\n换行", "第二段", "第三段"]
        assert doc.channel == "text"
        assert all(b.page == 0 for b in doc.blocks)

    def test_认带BOM的UTF8(self, tmp_path):
        from app.parse.txt import TxtParser

        p = self._write(tmp_path, "你好世界", enc="utf-8-sig")
        assert TxtParser().parse(p).raw_text() == "你好世界"

    def test_GB18030兜底(self, tmp_path):
        from app.parse.txt import TxtParser

        p = self._write(tmp_path, "导游业务：华东地区", enc="gb18030")
        assert TxtParser().parse(p).raw_text() == "导游业务：华东地区"

    def test_标注中文比例(self, tmp_path):
        from app.parse.txt import TxtParser

        p = self._write(tmp_path, "纯中文的一段\n\nHello world only english")
        doc = TxtParser().parse(p)
        assert doc.blocks[0].zh_ratio > 0.9
        assert doc.blocks[1].zh_ratio < 0.1

    def test_空文件报错(self, tmp_path):
        from app.parse.txt import TxtParser

        p = self._write(tmp_path, "   \n\n  \n")
        with pytest.raises(ParseError) as ei:
            TxtParser().parse(p)
        assert ei.value.kind == "empty"

    def test_缺文件(self):
        from app.parse.txt import TxtParser

        with pytest.raises(ParseError) as ei:
            TxtParser().parse(Path("不存在.txt"))
        assert ei.value.kind == "no_parser"


class TestParseDocumentDispatch:
    def test_按扩展名选txt(self, tmp_path):
        from app.parse import parse_document

        p = tmp_path / "a.md"
        p.write_bytes("标题\n\n正文".encode())
        assert parse_document(p).raw_text() == "标题\n正文"

    def test_无解析器报no_parser(self, tmp_path):
        from app.parse import parse_document

        with pytest.raises(ParseError) as ei:
            parse_document(tmp_path / "a.docx")
        assert ei.value.kind == "no_parser"


class TestImageParser:
    def _image(self, tmp_path: Path, name: str = "a.png") -> Path:
        from PIL import Image

        p = tmp_path / name
        Image.new("RGB", (64, 48), "white").save(p)
        return p

    def test_图片走视觉通道(self, tmp_path):
        from app.parse import parse_document

        p = self._image(tmp_path)
        doc = parse_document(p)
        assert doc.channel == "vision"
        assert doc.page_count == 1
        assert doc.blocks == []
        assert doc.page_images == [str(p)]

    def test_损坏图片报bad_image(self, tmp_path):
        from app.parse import parse_document

        p = tmp_path / "bad.png"
        p.write_bytes(b"not a real png")
        with pytest.raises(ParseError) as ei:
            parse_document(p)
        assert ei.value.kind == "bad_image"


class TestPdfRaster:
    @pytest.mark.skipif(not FIXTURE_PDF.exists(), reason="样板 PDF 不在本地")
    def test_能数页并渲染出JPEG(self):
        from app.parse.raster import pdf_page_count, render_pdf_page

        assert pdf_page_count(FIXTURE_PDF) > 0
        data, mime = render_pdf_page(FIXTURE_PDF, 0)
        assert mime == "image/jpeg"
        assert data.startswith(b"\xff\xd8"), "应是 JPEG 字节流"

    def test_页号越界报错(self, tmp_path):
        from app.parse.raster import render_pdf_page

        p = tmp_path / "x.pdf"
        p.write_bytes(b"%PDF-1.4\nbroken\n%%EOF\n")
        with pytest.raises(ParseError):
            render_pdf_page(p, 0)


# --------------------------------------------------------------------------
# 图谱分节切单元
# --------------------------------------------------------------------------
class TestGraphUnits:
    def test_按分节标题切(self):
        from app.jobs.engine import _graph_units

        text = "===== 图A =====\n内容甲\n\n===== 图B =====\n内容乙\n"
        units = _graph_units(text, "fallback")
        assert [u.title for u in units] == ["图A", "图B"]
        assert [u.zh for u in units] == ["内容甲", "内容乙"]
        assert [u.index for u in units] == [0, 1]

    def test_无标题整篇一单元(self):
        from app.jobs.engine import _graph_units

        units = _graph_units("没有分节的正文\n第二行", "daotu")
        assert len(units) == 1
        assert units[0].title == "daotu"
        assert units[0].zh == "没有分节的正文\n第二行"

    def test_空节跳过且index稠密(self):
        from app.jobs.engine import _graph_units

        text = "===== A =====\n\n===== B =====\n有内容\n===== C =====\n\n"
        units = _graph_units(text, "x")
        assert [u.title for u in units] == ["B"]
        assert units[0].index == 0

    def test_标题两侧空白去掉(self):
        from app.jobs.engine import _graph_units

        units = _graph_units("=====  图 A  =====\n正文\n", "x")
        assert units[0].title == "图 A"

    def test_带坐标正文按节切片并保留页号(self):
        from app.jobs.engine import _graph_units
        from app.parse.base import TextBlock

        blocks = [
            TextBlock("===== 第一篇 =====\n甲句。", page=0, order=0),
            TextBlock("===== 第二篇 =====\n乙句。", page=2, order=1),
        ]
        text = "\n".join(b.text for b in blocks)  # ParsedDoc.raw_text() 的形状
        units = _graph_units(text, "x", blocks=blocks)
        assert [u.zh for u in units] == ["甲句。", "乙句。"]
        assert [u.page for u in units] == [0, 2]
        assert [u.source_blocks[0].text for u in units] == ["甲句。", "乙句。"]
        assert [u.source_blocks[0].order for u in units] == [0, 1]
        # 节标题不属于正文：引文核对的块里不能混进标题
        assert all("====" not in b.text for u in units for b in u.source_blocks)

    def test_无标题时整篇坐标仍完整(self):
        from app.jobs.engine import _graph_units
        from app.parse.base import TextBlock

        blocks = [
            TextBlock("第一段正文。", page=1, order=0),
            TextBlock("第二段正文。", page=1, order=1),
        ]
        units = _graph_units("\n".join(b.text for b in blocks), "x", blocks=blocks)
        assert len(units) == 1
        assert [b.page for b in units[0].source_blocks] == [1, 1]


# --------------------------------------------------------------------------
# C 主题：多栏/表格版面的坐标与视觉行还原
# --------------------------------------------------------------------------
def _make_column_major_pdf(path: Path, cols: list[list[str]], xs: list[int]) -> None:
    """手工造一个「列优先内容流」的 PDF：先画完第一列所有行，再第二列。

    真实 PDF 表格常按列写内容流，pypdf 的 plain 模式会照内容流顺序输出
    （岛名全列完再面积列），而 layout 模式按视觉位置还原成「岛名 面积」同行。
    这是 C-3 测试要复现的拍平形态。用标准 Helvetica，不依赖中文字体。
    """
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    parts: list[str] = []
    for x, col in zip(xs, cols, strict=True):
        for r, text in enumerate(col):
            y = 760 - r * 24
            parts.append(f"BT /F1 10 Tf 1 0 0 1 {x} {y} Tm ({text}) Tj ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(parts).encode("latin-1"))
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as f:
        writer.write(f)


class TestMultiColumnLayout:
    """C-1/C-2/C-3：三栏表格按视觉行还原 + 坐标字段 + warning 聚合。"""

    COLS: ClassVar[list[list[str]]] = [
        ["Chongming", "Changxing", "Hengsha", "Putuo", "Dongtan"],
        ["1267", "88", "11", "8", "5"],
        ["No.1", "No.2", "No.3", "No.4", "No.5"],
    ]

    @pytest.fixture
    def doc(self, tmp_path):
        from app.parse.pdf import PdfParser

        path = tmp_path / "3col.pdf"
        _make_column_major_pdf(path, self.COLS, [60, 260, 460])
        return PdfParser().parse(path), path

    def test_列优先表格按视觉行还原不跨栏(self, doc):
        """岛名 面积 排名 必须回到同一行，不能拍成三列后又串行。"""
        parsed, _ = doc
        text = parsed.raw_text()
        for r in range(5):
            assert f"{self.COLS[0][r]} {self.COLS[1][r]} {self.COLS[2][r]}" in text

    def test_对齐空格被压缩(self, doc):
        parsed, _ = doc
        assert not any(re.search(r"\S {2,}\S", b.text) for b in parsed.blocks)

    def test_warning聚合为一条(self, doc):
        """列优先表格曾产生 6 条「段落起点匹配失败」淹没真问题，现在整页 1 条。"""
        parsed, _ = doc
        assert len(parsed.warnings) == 1
        assert "疑似多栏/表格" in parsed.warnings[0]

    def test_块带block_no与bbox(self, doc):
        """C-1/C-2：每块有页内块序号与真实坐标。"""
        parsed, _ = doc
        assert [b.block_no for b in parsed.blocks] == list(range(len(parsed.blocks)))
        assert all(b.bbox is not None for b in parsed.blocks)
        for b in parsed.blocks:
            left, bottom, right, top = b.bbox
            assert right > left and top > bottom

    def test_bbox落pages_json(self, doc):
        parsed, _ = doc
        pages = parsed.to_pages_json()
        assert pages[0]["page"] == 0
        first = pages[0]["blocks"][0]
        assert first["block_no"] == 0
        assert "bbox" in first and len(first["bbox"]) == 4

    def test_解析器版本已bump(self, doc):
        from app.parse.base import PARSER_VERSION

        parsed, _ = doc
        assert parsed.parser_version == PARSER_VERSION == "2"


# --------------------------------------------------------------------------
# C 主题阶段 2：可选 MinerU 外部引擎（不跑真 mineru，全部 mock 子进程）
# --------------------------------------------------------------------------
class _FakeMineruSettings:
    """只暴露 MineruParser 会读的四个配置项，避免碰真实 .env。"""

    mineru_enabled = True
    mineru_command = "mineru -p {input} -o {output} --tier {tier}"
    mineru_tier = "basic"
    mineru_timeout = 5


def _fake_mineru_run(payload, *, returncode: int = 0, stderr: str = ""):
    """假的子进程：从 argv 里找出输出目录，写一份 JSON 后返回成功。"""

    def _run(cmd, **_kwargs):
        outdir = Path(cmd[cmd.index("-o") + 1])
        target = outdir / "scan" / "scan_content_list.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr=stderr)

    return _run


class TestMineruParser:
    """C-5/C-6：MinerU 产物 → TextBlock，失败一律抛 ParseError 交给上层回退。"""

    @pytest.fixture
    def mock_mineru(self, monkeypatch, tmp_path):
        import app.parse.mineru as M

        monkeypatch.setattr(M, "get_settings", lambda: _FakeMineruSettings())
        pdf = tmp_path / "scan.pdf"
        pdf.write_bytes(b"%PDF-1.4\nscan\n%%EOF\n")
        return M, pdf, monkeypatch

    def test_content_list回填页号与阅读顺序(self, mock_mineru):
        M, pdf, mp = mock_mineru
        payload = [
            {"type": "text", "page_idx": 0, "text": "第一页正文。"},
            {"type": "text", "page_idx": 1, "text": "第二页第一行"},
            {"type": "text", "page_idx": 1, "text": "第二页第二行"},
        ]
        mp.setattr(M.subprocess, "run", _fake_mineru_run(payload))
        doc = M.MineruParser().parse(pdf)
        assert doc.channel == "text"
        assert doc.page_count == 2
        assert [(b.page, b.text, b.order, b.block_no) for b in doc.blocks] == [
            (0, "第一页正文。", 0, 0),
            (1, "第二页第一行", 1, 0),
            (1, "第二页第二行", 2, 1),
        ]
        # C-5 只回填 page/order/text，坐标随版本变化，宁缺勿错（不猜 bbox）。
        assert all(b.bbox is None for b in doc.blocks)
        assert doc.parser_version == M.MINERU_PARSER_VERSION
        assert "MinerU" in doc.warnings[0]

    def test_三栏表格按行还原不拍平(self, mock_mineru):
        """RTM 缺口 2 的原型：三列表格必须回到同一行供引文逐字命中。"""
        M, pdf, mp = mock_mineru
        payload = [
            {
                "type": "table",
                "page_idx": 0,
                "table_body": (
                    "<table><tr><td>崇明</td><td>1267</td><td>No.1</td></tr>"
                    "<tr><td>长兴</td><td>88</td><td>No.2</td></tr></table>"
                ),
            }
        ]
        mp.setattr(M.subprocess, "run", _fake_mineru_run(payload))
        doc = M.MineruParser().parse(pdf)
        assert "崇明 | 1267 | No.1" in doc.blocks[0].text
        assert "长兴 | 88 | No.2" in doc.blocks[0].text

    def test_页眉页脚页码被丢弃(self, mock_mineru):
        M, pdf, mp = mock_mineru
        payload = [
            {"type": "page_number", "page_idx": 0, "text": "第 5 页"},
            {"type": "text", "page_idx": 0, "text": "正文"},
        ]
        mp.setattr(M.subprocess, "run", _fake_mineru_run(payload))
        assert [b.text for b in M.MineruParser().parse(pdf).blocks] == ["正文"]

    def test_middle_json兜底(self, mock_mineru):
        M, pdf, mp = mock_mineru

        def _write_middle(cmd, **_kwargs):
            outdir = Path(cmd[cmd.index("-o") + 1])
            target = outdir / "scan" / "scan_middle.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(
                    {
                        "pdf_info": [
                            {
                                "page_idx": 2,
                                "preproc_blocks": [
                                    {
                                        "type": "text",
                                        "lines": [
                                            {"spans": [{"type": "text", "content": "第三页正文"}]}
                                        ],
                                    }
                                ],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, "", "")

        mp.setattr(M.subprocess, "run", _write_middle)
        doc = M.MineruParser().parse(pdf)
        assert [(b.page, b.text) for b in doc.blocks] == [(2, "第三页正文")]

    def test_4x_docvortex_middle_json(self, mock_mineru):
        """实测 MinerU 4.5.6：`<stem>.json` + `pages[].blocks[].content[]`。"""
        M, pdf, mp = mock_mineru

        def _write_v4(cmd, **_kwargs):
            outdir = Path(cmd[cmd.index("-o") + 1])
            target = outdir / "scan.json"
            target.write_text(
                json.dumps(
                    {
                        "schema": "docvortex.middle",
                        "schema_version": "2.1",
                        "pages": [
                            {
                                "page_idx": 0,
                                "blocks": [
                                    {
                                        "type": "header",
                                        "content": [{"type": "text", "content": "页眉"}],
                                    },
                                    {
                                        "type": "page_number",
                                        "content": [{"type": "text", "content": "3"}],
                                    },
                                    {
                                        "type": "doc_title",
                                        "content": [{"type": "text", "content": "第一章 华北地区"}],
                                    },
                                    {
                                        "type": "table",
                                        "content": [
                                            {
                                                "type": "table",
                                                "content": (
                                                    "<table><tr><td>崇明</td><td>1267</td></tr>"
                                                    "<tr><td>长兴</td><td>88</td></tr></table>"
                                                ),
                                            }
                                        ],
                                    },
                                ],
                            },
                            {
                                "page_idx": 1,
                                "blocks": [
                                    {
                                        "type": "text",
                                        "content": [{"type": "text", "content": "第二页正文"}],
                                    }
                                ],
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, "", "")

        mp.setattr(M.subprocess, "run", _write_v4)
        doc = M.MineruParser().parse(pdf)
        assert [(b.page, b.text) for b in doc.blocks] == [
            (0, "第一章 华北地区"),
            (0, "崇明 | 1267\n长兴 | 88"),
            (1, "第二页正文"),
        ]

    def test_相对路径输入转绝对路径(self, mock_mineru, monkeypatch):
        M, pdf, mp = mock_mineru
        seen = {}

        def _capture(cmd, **_kwargs):
            seen["input"] = cmd[cmd.index("-p") + 1]
            return _fake_mineru_run([{"type": "text", "page_idx": 0, "text": "正文"}])(
                cmd, **_kwargs
            )

        mp.setattr(M.subprocess, "run", _capture)
        monkeypatch.chdir(pdf.parent)
        M.MineruParser().parse(Path(pdf.name))
        assert Path(seen["input"]).is_absolute()

    def test_默认命令模板对齐4x(self):
        from app.core.config import Settings

        cmd = Settings().mineru_command
        assert cmd.startswith("mineru-kit parse {input} -o {output}")
        assert "-f middle_json" in cmd and "--tier {tier}" in cmd

    def test_坏JSON抛ParseError(self, mock_mineru):
        M, pdf, mp = mock_mineru
        mp.setattr(M.subprocess, "run", _fake_mineru_run("{not json"))
        with pytest.raises(ParseError) as exc:
            M.MineruParser().parse(pdf)
        assert exc.value.kind == "mineru_bad_json"

    def test_超时抛ParseError(self, mock_mineru):
        M, pdf, mp = mock_mineru

        def _slow(cmd, **_kwargs):
            raise subprocess.TimeoutExpired(cmd, 5)

        mp.setattr(M.subprocess, "run", _slow)
        with pytest.raises(ParseError) as exc:
            M.MineruParser().parse(pdf)
        assert exc.value.kind == "mineru_timeout"

    def test_非零退出码抛ParseError(self, mock_mineru):
        M, pdf, mp = mock_mineru
        mp.setattr(M.subprocess, "run", _fake_mineru_run([], returncode=2, stderr="model missing"))
        with pytest.raises(ParseError) as exc:
            M.MineruParser().parse(pdf)
        assert exc.value.kind == "mineru_failed"
        assert "model missing" in exc.value.message

    def test_空结果抛ParseError(self, mock_mineru):
        M, pdf, mp = mock_mineru
        mp.setattr(M.subprocess, "run", _fake_mineru_run([]))
        with pytest.raises(ParseError) as exc:
            M.MineruParser().parse(pdf)
        assert exc.value.kind == "mineru_empty"

    def test_命令模板替换占位符且路径含空格不裂开(self):
        from app.parse.mineru import build_command

        path = Path("/tmp/a b/scan.pdf")
        outdir = Path("/tmp/o u t")
        cmd = build_command(
            'my-mineru parse "{input}" --out "{output}" -t {tier}',
            path=path,
            outdir=outdir,
            tier="basic",
        )
        # Path 在 Windows 上会把正斜杠归一成反斜杠，断言用 str(Path) 保持跨平台。
        assert cmd == [
            "my-mineru",
            "parse",
            str(path),
            "--out",
            str(outdir),
            "-t",
            "basic",
        ]

    def test_命令模板缺占位符报配置错(self):
        from app.parse.mineru import build_command

        with pytest.raises(ParseError) as exc:
            build_command("mineru --help", path=Path("a.pdf"), outdir=Path("o"), tier="basic")
        assert exc.value.kind == "mineru_config"
