"""F11 加工引擎（``app.jobs.graph``）测试。

不打真 LLM：``build_plan`` 与 ``resolve_extractor`` 换假件，把引擎语义（草稿落
``results_json``、无模型即失败、续跑不重调、取消在单元边界）单独钉死。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from app.db.models import File, FileParse, Job, Project
from app.graph.extract import GraphNodeDraft, GraphUnit
from app.jobs import engine as E
from app.jobs.graph import GraphEngine, GraphExtractorBundle, NoProviderError
from app.llm.base import Usage
from app.parse.base import ParseError
from sqlalchemy import select
from sqlalchemy.orm import Session

FILE_ID = "g" * 32


def _engine():
    from app.db.session import engine

    return engine


@pytest.fixture
def rig() -> Iterator[dict]:
    with Session(_engine()) as s:
        p = Project(name="图谱", type="graph")
        s.add(p)
        s.commit()
        pid = p.id
        s.add(
            File(
                id=FILE_ID,
                project_id=pid,
                server_path=f"{FILE_ID[:2]}/{FILE_ID}.pdf",
                orig_name="a.pdf",
                sha256=FILE_ID * 2,
                size=10,
                parse_channel="text",
            )
        )
        s.commit()
        yield {"project": pid}


def _unit(index: int, title: str) -> E.Unit:
    return E.Unit(
        index=index, title=title, zh=f"{title}正文", en="", page=index + 1, zh_page=index + 1
    )


class _FakeStorage:
    """把 ``get_storage().abs_path`` 指到临时文件，避免往 var_test 里写实体。"""

    def __init__(self, path: Path) -> None:
        self.path = path

    def abs_path(self, _rel: str) -> Path:
        return self.path


class FakeExtractor:
    """按调用计数返回预置 GraphUnit，可抛异常。"""

    def __init__(self, unit: GraphUnit | None = None, *, raises: BaseException | None = None):
        self.unit = unit
        self.raises = raises
        self.calls: list[str] = []
        self.image_calls: list[tuple[int, str]] = []

    async def extract_async(
        self, text: str, *, title: str, loc_page: int, blocks=None
    ) -> GraphUnit:
        self.calls.append(title)
        if self.raises is not None:
            raise self.raises
        if self.unit is not None:
            return self.unit
        return _graph_unit(title, loc_page)

    async def extract_image_async(
        self, image: bytes, *, mime: str, title: str, loc_page: int = 0
    ) -> GraphUnit:
        self.calls.append(title)
        self.image_calls.append((len(image), mime))
        if self.raises is not None:
            raise self.raises
        if self.unit is not None:
            return self.unit
        return _graph_unit(title, loc_page)


def _graph_unit(title: str, loc_page: int) -> GraphUnit:
    return GraphUnit(
        title=title,
        loc_page=loc_page,
        categories=[f"{title}类"],
        nodes=[
            GraphNodeDraft(
                name=f"{title}#0", weight=2, category_index=0, summary=f"{title}概要", quote="原文"
            )
        ],
        usage=Usage(prompt_tokens=100, completion_tokens=20),
    )


def _make_bundle(fx: FakeExtractor) -> GraphExtractorBundle:
    return GraphExtractorBundle(fx, "fake", "fake-model")


def _patch(titles: list[str], bundle: GraphExtractorBundle) -> None:
    from app.jobs import graph as G

    units = [_unit(i, t) for i, t in enumerate(titles)]
    G.build_plan = lambda db, f: E.Plan(file_id=f.id, units=units)  # type: ignore[assignment]
    G.resolve_extractor = lambda db, pid: bundle  # type: ignore[assignment]


def _patch_plan(titles: list[str]) -> None:
    from app.jobs import graph as G

    units = [_unit(i, t) for i, t in enumerate(titles)]
    G.build_plan = lambda db, f: E.Plan(file_id=f.id, units=units)  # type: ignore[assignment]


def _new_job(pid: str) -> str:
    with Session(_engine()) as s:
        j = Job(
            project_id=pid,
            type="graph_extract",
            status="queued",
            checkpoint_json={"file_id": FILE_ID, "done": [], "failed": []},
        )
        s.add(j)
        s.commit()
        return j.id


def _job(jid: str) -> Job:
    with Session(_engine()) as s:
        j = s.get(Job, jid)
        s.expunge(j)
        return j


@pytest.fixture(autouse=True)
def _restore_globals() -> Iterator[None]:
    from app.jobs import graph as G

    real_build, real_resolve = G.build_plan, G.resolve_extractor
    yield
    G.build_plan, G.resolve_extractor = real_build, real_resolve


class Test正常流程:
    @pytest.mark.asyncio
    async def test_should_write_draft_and_finish_success(self, rig):
        fx = FakeExtractor()
        _patch(["甲", "乙"], _make_bundle(fx))
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "success"
        j = _job(jid)
        assert j.status == "success"
        assert j.progress == 100
        assert j.done_units == 2
        res = j.results_json
        assert set(res["units"]) == {"0000:甲", "0001:乙"}
        assert res["status"] == "pending_confirm"
        assert len(res["draft"]["nodes"]) == 2
        assert j.tokens_used == 240  # 100+20 每篇
        assert len(fx.calls) == 2

    @pytest.mark.asyncio
    async def test_should_fail_when_has_no_done_unit(self, rig):
        fx = FakeExtractor(unit=GraphUnit(title="空", loc_page=1, categories=[], nodes=[]))
        _patch(["甲"], _make_bundle(fx))
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "failed"
        j = _job(jid)
        assert j.status == "failed"
        assert "所有篇目" in j.error

    @pytest.mark.asyncio
    async def test_should_fail_job_without_llm(self, rig):
        from app.jobs import graph as G

        _patch_plan(["甲"])

        def _boom(db, pid):
            raise NoProviderError("项目未绑定模型档案")

        G.resolve_extractor = _boom  # type: ignore[assignment]
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "failed"
        assert "未绑定模型档案" in _job(jid).error
        assert _job(jid).done_units == 0

    @pytest.mark.asyncio
    async def test_should_cancel_at_unit_boundary(self, rig):
        fx = FakeExtractor()
        _patch(["甲", "乙"], _make_bundle(fx))
        eng = GraphEngine(_new_job(rig["project"]))
        eng.on_unit = lambda _u, _o: eng.request_cancel()
        assert await eng.run() == "cancelled"
        j = _job(eng.job_id)
        assert j.status == "cancelled"
        assert j.done_units == 1
        assert len(fx.calls) == 1
        assert "0000:甲" in j.results_json["units"]
        assert "draft" not in j.results_json

    @pytest.mark.asyncio
    async def test_should_empty_source_fail_unit(self, rig):
        from app.jobs import graph as G

        def _empty(db, f):
            return E.Plan(
                file_id=f.id, units=[E.Unit(index=0, title="无正文", zh="", en="", page=1)]
            )

        G.build_plan = _empty  # type: ignore[assignment]
        G.resolve_extractor = lambda db, pid: _make_bundle(FakeExtractor())  # type: ignore[assignment]
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "failed"
        j = _job(jid)
        assert j.failed_units_json[0]["reason"] == "empty_source"
        assert len(j.failed_units_json) == 1


class Test续跑:
    @pytest.mark.asyncio
    async def test_should_not_recall_llm_on_resume(self, rig):
        fx = FakeExtractor()
        _patch(["甲", "乙"], _make_bundle(fx))
        jid = _new_job(rig["project"])
        await GraphEngine(jid).run()
        assert len(fx.calls) == 2

        fx2 = FakeExtractor()
        _patch(["甲", "乙"], _make_bundle(fx2))
        with Session(_engine()) as s:
            s.get(Job, jid).status = "queued"
            s.commit()
        assert await GraphEngine(jid).run() == "success"
        assert fx2.calls == [], "完成过的篇不该再调模型"
        assert _job(jid).done_units == 2
        assert len(_job(jid).results_json["draft"]["nodes"]) == 2

    @pytest.mark.asyncio
    async def test_should_preserve_tokens_across_resume(self, rig):
        fx = FakeExtractor()
        _patch(["甲", "乙"], _make_bundle(fx))
        jid = _new_job(rig["project"])
        await GraphEngine(jid).run()
        first = _job(jid).tokens_used

        _patch(["甲", "乙"], _make_bundle(FakeExtractor()))
        with Session(_engine()) as s:
            s.get(Job, jid).status = "queued"
            s.commit()
        await GraphEngine(jid).run()
        assert _job(jid).tokens_used == first

    @pytest.mark.asyncio
    async def test_should_finalize_idempotently_from_results(self, rig):
        """收尾只读 results_json：崩在收尾前，续跑不会重调模型、草稿仍在。"""
        fx = FakeExtractor()
        _patch(["甲", "乙"], _make_bundle(fx))
        jid = _new_job(rig["project"])
        await GraphEngine(jid).run()
        # 模拟收尾前进程被杀
        with Session(_engine()) as s:
            s.get(Job, jid).status = "failed"
            s.commit()
        fx2 = FakeExtractor(raises=RuntimeError("收尾不该再调抽取"))
        _patch(["甲", "乙"], _make_bundle(fx2))
        assert await GraphEngine(jid).run() == "success"
        assert fx2.calls == []
        j = _job(jid)
        assert len(j.results_json["draft"]["nodes"]) == 2
        assert j.results_json["status"] == "pending_confirm"


class Test视觉单元:
    def _png(self, tmp_path) -> str:
        from PIL import Image

        p = tmp_path / "mind.png"
        Image.new("RGB", (64, 48), "white").save(p)
        return str(p)

    @pytest.mark.asyncio
    async def test_should_call_vision_extractor_for_image_unit(self, rig, tmp_path):
        from app.jobs import graph as G

        img = self._png(tmp_path)
        text_fx = FakeExtractor()
        vision_fx = FakeExtractor()
        bundle = GraphExtractorBundle(
            text_fx,
            "deepseek",
            "deepseek-chat",
            vision_extractor=vision_fx,
            vision_provider="qwen",
            vision_model="qwen-vl-max",
        )
        G.build_plan = lambda db, f: E.Plan(  # type: ignore[assignment]
            file_id=f.id,
            units=[
                E.Unit(
                    index=0,
                    title="思维导图",
                    zh="",
                    en="",
                    page=0,
                    zh_page=0,
                    image_path=img,
                )
            ],
        )
        G.resolve_extractor = lambda db, pid: bundle  # type: ignore[assignment]
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "success"

        assert text_fx.calls == [], "图片单元不该走文本抽取"
        assert vision_fx.calls == ["思维导图"]
        assert vision_fx.image_calls and vision_fx.image_calls[0][1] == "image/jpeg"
        assert "0000:思维导图" in _job(jid).results_json["units"]

    @pytest.mark.asyncio
    async def test_should_fail_with_actionable_reason_without_vision_model(self, rig, tmp_path):
        from app.jobs import graph as G

        img = self._png(tmp_path)
        G.build_plan = lambda db, f: E.Plan(  # type: ignore[assignment]
            file_id=f.id,
            units=[
                E.Unit(index=0, title="图", zh="", en="", page=0, image_path=img),
            ],
        )
        G.resolve_extractor = lambda db, pid: _make_bundle(FakeExtractor())  # type: ignore[assignment]
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "failed"
        failure = _job(jid).failed_units_json[0]
        assert failure["reason"] == "vision_not_configured"
        assert "视觉模型" in failure["message"]

    @pytest.mark.asyncio
    async def test_should_surface_why_vision_is_missing(self, rig, tmp_path):
        """失败原因要带具体缘由（如「DeepSeek 没有视觉模型」），不能只说「没配置」。"""
        from app.jobs import graph as G

        img = self._png(tmp_path)
        G.build_plan = lambda db, f: E.Plan(  # type: ignore[assignment]
            file_id=f.id,
            units=[E.Unit(index=0, title="图", zh="", en="", page=0, image_path=img)],
        )
        G.resolve_extractor = lambda db, pid: GraphExtractorBundle(  # type: ignore[assignment]
            None,
            None,
            None,
            vision_error="DeepSeek 没有视觉模型，图片与扫描件无法抽取。",
        )
        jid = _new_job(rig["project"])
        assert await GraphEngine(jid).run() == "failed"
        failure = _job(jid).failed_units_json[0]
        assert failure["reason"] == "vision_not_configured"
        assert "没有视觉模型" in failure["message"]

    def test_build_plan_should_make_one_unit_per_image(self, rig, tmp_path, monkeypatch):
        from app.jobs import graph as G

        img = self._png(tmp_path)
        monkeypatch.setattr(E, "get_storage", lambda: _FakeStorage(Path(img)))
        with Session(_engine()) as s:
            f = s.get(File, FILE_ID)
            f.parse_channel = "vision"
            s.commit()
            f = s.get(File, FILE_ID)
            plan = G.build_plan(s, f)
            s.commit()
            assert len(plan.units) == 1
            u = plan.units[0]
            assert u.image_path == img
            assert u.image_page is None
            rows = list(s.scalars(select(FileParse).where(FileParse.file_id == FILE_ID)))
            assert rows[-1].channel == "vision"
            assert rows[-1].pages_json == [{"page": 0, "blocks": [], "image": True}]

    def test_build_plan_should_fall_back_to_vision_for_scanned_pdf(
        self, rig, tmp_path, monkeypatch
    ):
        """扫描件 PDF 没有文本层：图谱项目自动切视觉通道，一页一个单元。"""
        from app.jobs import graph as G

        pdf = tmp_path / "scan.pdf"
        pdf.write_bytes(b"%PDF-1.4\nscan\n%%EOF\n")

        def _scan(_path):
            raise ParseError("scan_needs_vision", "疑似扫描件")

        monkeypatch.setattr(E, "parse_document", _scan)
        monkeypatch.setattr(E, "pdf_page_count", lambda _p: 3)
        monkeypatch.setattr(
            E,
            "get_storage",
            lambda: _FakeStorage(pdf),
        )
        with Session(_engine()) as s:
            f = s.get(File, FILE_ID)
            plan = G.build_plan(s, f)
            s.commit()
            assert len(plan.units) == 3
            assert [u.image_page for u in plan.units] == [0, 1, 2]
            assert all(u.image_path == str(pdf) for u in plan.units)
            assert s.get(File, FILE_ID).parse_channel == "vision"

    def test_build_plan_should_use_mineru_for_scanned_pdf(self, rig, tmp_path, monkeypatch):
        """C-8：启用 MinerU 后扫描件走文本通道，不再依赖 OCR 桥接 txt。"""
        from app.jobs import graph as G
        from app.parse.base import ParsedDoc, TextBlock

        pdf = tmp_path / "scan.pdf"
        pdf.write_bytes(b"%PDF-1.4\nscan\n%%EOF\n")

        def _scan(_path):
            raise ParseError("scan_needs_vision", "疑似扫描件")

        def _mineru(path):
            return ParsedDoc(
                channel="text",
                page_count=1,
                blocks=[TextBlock(text="正文", page=0, order=0)],
                parser_version="mineru-2",
            )

        monkeypatch.setattr(E, "parse_document", _scan)
        monkeypatch.setattr(E, "try_mineru_pdf", _mineru)
        monkeypatch.setattr(E, "pdf_page_count", lambda _p: 3)
        monkeypatch.setattr(E, "get_storage", lambda: _FakeStorage(pdf))
        with Session(_engine()) as s:
            f = s.get(File, FILE_ID)
            plan = G.build_plan(s, f)
            s.commit()
            assert len(plan.units) == 1
            assert plan.units[0].image_path is None
            assert [b.text for b in plan.units[0].source_blocks] == ["正文"]
            assert s.get(File, FILE_ID).parse_channel == "text"
            rows = list(s.scalars(select(FileParse).where(FileParse.file_id == FILE_ID)))
            assert rows[-1].channel == "text"
            assert rows[-1].parser_version == "mineru-2"

    def test_build_plan_should_fallback_when_mineru_fails(self, rig, tmp_path, monkeypatch):
        """C-6：MinerU 失败只回退视觉通道，绝不把资料判成空内容。"""
        from app.jobs import graph as G

        pdf = tmp_path / "scan.pdf"
        pdf.write_bytes(b"%PDF-1.4\nscan\n%%EOF\n")

        def _scan(_path):
            raise ParseError("scan_needs_vision", "疑似扫描件")

        monkeypatch.setattr(E, "parse_document", _scan)
        monkeypatch.setattr(E, "try_mineru_pdf", lambda _p: None)
        monkeypatch.setattr(E, "pdf_page_count", lambda _p: 3)
        monkeypatch.setattr(E, "get_storage", lambda: _FakeStorage(pdf))
        with Session(_engine()) as s:
            f = s.get(File, FILE_ID)
            plan = G.build_plan(s, f)
            s.commit()
            assert [u.image_page for u in plan.units] == [0, 1, 2]
            assert s.get(File, FILE_ID).parse_channel == "vision"

    def test_build_plan_should_retry_mineru_on_previous_vision_file(
        self, rig, tmp_path, monkeypatch
    ):
        """上一轮回退过视觉的文件，启用 MinerU 后应能回到文本通道。"""
        from app.jobs import graph as G
        from app.parse.base import ParsedDoc, TextBlock

        pdf = tmp_path / "scan.pdf"
        pdf.write_bytes(b"%PDF-1.4\nscan\n%%EOF\n")

        def _mineru(path):
            return ParsedDoc(
                channel="text", page_count=1, blocks=[TextBlock(text="补跑正文", page=0, order=0)]
            )

        monkeypatch.setattr(E, "try_mineru_pdf", _mineru)
        monkeypatch.setattr(E, "pdf_page_count", lambda _p: 3)
        monkeypatch.setattr(E, "get_storage", lambda: _FakeStorage(pdf))
        with Session(_engine()) as s:
            f = s.get(File, FILE_ID)
            f.parse_channel = "vision"
            s.commit()
            plan = G.build_plan(s, f)
            s.commit()
            assert len(plan.units) == 1
            assert plan.units[0].image_path is None
            assert [b.text for b in plan.units[0].source_blocks] == ["补跑正文"]
            assert s.get(File, FILE_ID).parse_channel == "text"


class Test模型档案解析:
    def test_should_use_separate_vision_key(self, rig):
        from app.core.security import encrypt_secret
        from app.db.models import ApiKey, ModelProfile
        from app.jobs.graph import resolve_extractor

        with Session(_engine()) as s:
            tk = ApiKey(
                provider="deepseek",
                label="文本",
                secret_enc=encrypt_secret("sk-text"),
                secret_mask="sk-t***",
            )
            vk = ApiKey(
                provider="qwen",
                label="视觉",
                secret_enc=encrypt_secret("sk-vision"),
                secret_mask="sk-v***",
            )
            s.add_all([tk, vk])
            s.commit()
            profile = ModelProfile(
                name="双通道",
                text_provider_id=tk.id,
                text_model="deepseek-chat",
                vision_provider_id=vk.id,
                vision_model="qwen-vl-max",
            )
            s.add(profile)
            s.commit()
            project = s.get(Project, rig["project"])
            project.api_profile_json = {"model_profile_id": profile.id}
            s.commit()

            bundle = resolve_extractor(s, rig["project"])
            assert bundle.extractor is not None
            assert (bundle.provider, bundle.model) == ("deepseek", "deepseek-chat")
            assert bundle.vision_extractor is not None
            assert (bundle.vision_provider, bundle.vision_model) == ("qwen", "qwen-vl-max")
            image_unit = E.Unit(index=0, title="图", zh="", en="", page=0, image_path="x.png")
            assert bundle.for_unit(image_unit).provider == "qwen"
            text_unit = E.Unit(index=0, title="文", zh="正文", en="", page=0)
            assert bundle.for_unit(text_unit).provider == "deepseek"

    def test_should_reuse_text_key_when_provider_supports_vision(self, rig):
        """老档案只绑了文本 Key：厂商支持视觉时复用该 Key + 默认视觉模型。"""
        from app.core.security import encrypt_secret
        from app.db.models import ApiKey, ModelProfile
        from app.jobs.graph import resolve_extractor

        with Session(_engine()) as s:
            key = ApiKey(
                provider="qwen",
                label="千问",
                secret_enc=encrypt_secret("sk-qwen"),
                secret_mask="sk-q***",
            )
            s.add(key)
            s.commit()
            profile = ModelProfile(
                name="仅文本",
                text_provider_id=key.id,
                text_model="qwen-plus",
            )
            s.add(profile)
            s.commit()
            project = s.get(Project, rig["project"])
            project.api_profile_json = {"model_profile_id": profile.id}
            s.commit()

            bundle = resolve_extractor(s, rig["project"])
            assert bundle.vision_extractor is not None
            assert bundle.vision_provider == "qwen"
            assert bundle.vision_model == "qwen-vl-max"

    def test_should_explain_when_provider_has_no_vision_model(self, rig):
        """只绑 DeepSeek：要说出「这家没有视觉模型」，而不是笼统的「未配置」。

        用户的实际处境就是这样：手里只有一把 DeepSeek Key，在视觉 Key 里选了它，
        界面只显示「视觉 未启用」，看不出该去加一家支持视觉的服务商。
        """
        from app.core.security import encrypt_secret
        from app.db.models import ApiKey, ModelProfile
        from app.jobs.graph import resolve_extractor

        with Session(_engine()) as s:
            key = ApiKey(
                provider="deepseek",
                label="只有这把",
                secret_enc=encrypt_secret("sk-ds"),
                secret_mask="sk-d***",
            )
            s.add(key)
            s.commit()
            profile = ModelProfile(
                name="只有 DeepSeek",
                text_provider_id=key.id,
                text_model="deepseek-chat",
                # 用户把同一把 Key 也填进了视觉槽位（UI 允许这么选）
                vision_provider_id=key.id,
            )
            s.add(profile)
            s.commit()
            project = s.get(Project, rig["project"])
            project.api_profile_json = {"model_profile_id": profile.id}
            s.commit()

            bundle = resolve_extractor(s, rig["project"])
            assert bundle.extractor is not None
            assert bundle.vision_extractor is None
            assert "没有视觉模型" in (bundle.vision_error or "")
            assert "千问" in (bundle.vision_error or "")
