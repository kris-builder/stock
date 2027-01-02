import hashlib
import os
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from backend.copilot import announcements, disclosures, research
from backend.copilot.financials import Financials
from backend.copilot.market_intel import AnnouncementSyncItem
from backend.copilot.models import MarketError
from backend.copilot.research_sources import FINANCE, SH, collect, financial
from backend.copilot.service import CopilotService

SYM = "300750.SZ"
END = datetime(2025, 4, 16, 15, tzinfo=SH)
URL = "https://static.cninfo.com.cn/report.pdf"
RAW = b"%PDF-test"
SHA = hashlib.sha256(RAW).hexdigest()


@pytest.fixture
def directory(monkeypatch, tmp_path):
    root = tmp_path / "disclosures"
    monkeypatch.setenv("COPILOT_DISCLOSURES_DIR", str(root))
    return root


def test_atomic_write_and_failed_replace(directory, monkeypatch):
    replace = os.replace
    target = directory / f"{SHA}.pdf"

    def check(tmp, dest):
        assert Path(tmp).parent == dest.parent == directory
        assert Path(tmp).read_bytes() == RAW and not dest.exists()
        replace(tmp, dest)

    monkeypatch.setattr(os, "replace", check)
    assert disclosures.save_pdf(RAW, SHA) == str(target)
    monkeypatch.setattr(os, "replace", Mock(side_effect=OSError("disk failure")))
    with pytest.raises(OSError):
        disclosures.save_pdf(RAW, SHA)
    assert list(directory.iterdir()) == [target] and target.read_bytes() == RAW


def test_original_page_and_cash_cell(directory, monkeypatch):
    db = MagicMock()
    conn = db.connect.return_value.__enter__.return_value
    row = {
        "id": uuid4(),
        "title": "2024年年度报告",
        "detail_url": URL,
        "attachment_url": URL,
        "published_at": END,
        "published_precision": "timestamp",
        "report_period": date(2024, 12, 31),
        "symbol": SYM,
        "source_name": "巨潮资讯",
    }
    doc = {"id": uuid4(), "content_version": 1, "retrieved_at": END, "content_sha256": SHA}
    prior = dict(
        doc,
        file_path=str(directory / f"{SHA}.pdf"),
        requested_url=URL,
        final_url=URL,
        parser_version=disclosures.VERSION,
    )
    conn.execute.return_value.fetchone.side_effect = [row, None, None, doc, row, prior, row, prior]
    cell = {
        "page_number": 4,
        "paragraph_index": 1,
        "row": "经营活动产生的现金流量净额",
        "current": "30",
        "prior": "20",
        "unit": "元",
    }
    pages = [
        {"text": "股票代码：300750", "tables": []},
        {"text": "", "tables": []},
        {"text": "本年度\n研发投入增加。投资活动现金流下降。", "tables": []},
        {"text": cell["row"], "tables": [], "cell": cell},
    ]
    download = Mock(return_value=(RAW, URL))
    parse = Mock(return_value=pages)
    monkeypatch.setattr(disclosures, "download", download)
    monkeypatch.setattr(disclosures, "extract", parse)

    def query(q):
        end = datetime.now(SH) + timedelta(days=1)
        return disclosures.original(db, None, SYM, "2024年报" + q, end, lambda fn: fn())[0]

    hit = query("研发投入在哪一页")
    assert hit["page_number"] == 3 and hit["paragraph_index"] == 2
    assert "本年度\n研发投入增加" in hit["excerpt"] and "cell" not in hit
    assert hit["document_id"] == str(doc["id"]) and "file_path" not in hit
    assert query("经营现金流原表")["cell"] == cell
    hit = query("投资活动现金流")
    assert hit["page_number"] == 3 and "cell" not in hit
    download.assert_called_once_with(URL)
    assert all(call.args == (RAW, 2024) for call in parse.call_args_list)
    assert (directory / f"{SHA}.pdf").read_bytes() == RAW
    sql = [call.args[0].lower() for call in conn.execute.call_args_list]
    assert not any("announcement_parent" in stmt for stmt in sql)
    assert sum("insert into announcement_chunk" in stmt for stmt in sql) == 3


def test_attachment_requires_owned_reference_and_valid_local_file(directory, monkeypatch):
    doc_id = str(uuid4())
    ref = {"document_id": doc_id, "page_number": 2}
    report = {"report_json": {"evidence_refs": [ref]}}
    monkeypatch.setattr(research, "owned", lambda *_: report)
    doc = {"file_path": disclosures.save_pdf(RAW, SHA), "content_sha256": SHA}
    db = MagicMock()
    db.connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = doc

    def read():
        return research.Research.attachment(SimpleNamespace(db=db), "owner", uuid4(), doc_id)

    def denied():
        with pytest.raises(MarketError) as error:
            read()
        assert error.value.status == 404

    assert read() == RAW
    report["report_json"]["evidence_refs"] = []
    denied()
    report["report_json"]["evidence_refs"] = [ref]
    path = Path(doc["file_path"])
    path.write_bytes(b"corrupt")
    denied()
    path.unlink()
    denied()
    (directory.parent / path.name).write_bytes(RAW)
    doc["file_path"] = str(directory / ".." / path.name)
    denied()
    doc["file_path"] = None
    denied()


@pytest.mark.parametrize("enabled", [False, True])
def test_ingest_and_query_embeddings(monkeypatch, enabled):
    db = MagicMock()
    conn = db.connect.return_value.__enter__.return_value
    conn.execute.return_value.fetchone.return_value = {"id": uuid4()}
    conn.execute.return_value.fetchall.return_value = []
    provider = Mock() if enabled else None
    embed = Mock(side_effect=lambda _, inputs: ["[1]"] * len(inputs))
    monkeypatch.setattr(announcements, "embed_literals", embed)
    service = announcements.Announcements(db, provider)
    item = AnnouncementSyncItem("公告", END, "test", URL, "研发投入")
    assert service.ingest_batch(SYM, [item]) == 1
    assert (
        service.ingest(SYM, item.title, END, "test", URL, item.content_markdown, None)["chunks_ingested"] == 1
    )
    assert service.search(SYM, "研发", 2)["retrieval_mode"] == ("hybrid" if enabled else "fts_only")
    writes = conn.cursor.return_value.__enter__.return_value.executemany.call_args_list
    assert len(writes) == 2
    assert all(call.args[1][0][-1] == ("[1]" if enabled else None) for call in writes)
    assert embed.call_count == (3 if enabled else 0)


def test_service_embedding_opt_in(monkeypatch):
    factory = Mock()
    monkeypatch.setattr("backend.copilot.service.OpenAIEmbeddings.from_environment", factory)
    monkeypatch.delenv("COPILOT_ANNOUNCEMENT_RAG_ENABLED", raising=False)

    def configured(**args):
        service = CopilotService("postgresql://localhost/test", **args)
        try:
            return service.announcements.embeddings
        finally:
            service.close()

    assert configured() is None
    assert factory.call_count == 1  # memory_store only; announcement RAG remains opt-in
    monkeypatch.setenv("COPILOT_ANNOUNCEMENT_RAG_ENABLED", "1")
    assert configured() is factory.return_value
    assert factory.call_count == 3  # memory_store + announcements
    injected = Mock()
    assert configured(embeddings=injected) is injected
    assert factory.call_count == 3  # injected embeddings reused without calling factory


def test_late_sync_keeps_publication_and_close_cutoffs():
    row = {
        "report_period": date(2024, 12, 31),
        "published_at": END - timedelta(days=2),
        "updated_at": END + timedelta(days=5),
        "revenue": Decimal(120),
        "net_profit": None,
        "operating_cash_flow": None,
        "equity": None,
        "operating_cost": None,
        "source_title": "年报",
        "source_url": URL,
        "valuation_date": END.date(),
        "pe_ttm": Decimal(10),
        "pb": Decimal(1),
    }
    before = financial([row], END - timedelta(seconds=1))[0]["metric"]
    assert before["revenue"] == "120.00" and before["pe_ttm"] is before["pb"] is None
    assert financial([row], END)[0]["metric"]["pe_ttm"] == "10.00"
    assert not financial([dict(row, published_at=END + timedelta(seconds=1))], END)
    assert not financial([dict(row, published_at=END, published_precision="date_only")], END)


def test_cold_without_source_or_on_failure(monkeypatch):
    engine = MagicMock()
    monkeypatch.setattr(Financials, "_stored", lambda *_: [])
    engine.call.side_effect = lambda _, fn, **usage: fn()
    service = engine.service.financials
    run = {"symbol": SYM, "as_of": END, "spec": {"scope": [FINANCE]}}
    service.source = None
    assert collect(engine, None, run, FINANCE, "营收", "gather") == []
    engine.call.assert_not_called()
    service.source = Mock()
    service._reports.side_effect = MarketError(503, "DATA_SOURCE_UNAVAILABLE", "offline")
    assert collect(engine, None, run, FINANCE, "营收", "gather") == []
    service._reports.assert_called_once_with(SYM)


def test_forward_migration_ddl():
    migrations = Path(disclosures.__file__).parent / "migrations"
    original = (migrations / "009_research_sources.sql").read_text(encoding="utf8")
    sql = (migrations / "011_wave2_storage_slimming.sql").read_text(encoding="utf8")
    statements = re.sub(r"--[^\n]*", "", sql).lower().strip().split(";")
    assert statements.pop() == ""
    ddl = {" ".join(s.split()) for s in statements}
    removed = set(re.findall(r"CREATE TABLE (\w+)", original)) - {
        "announcement_directory",
        "announcement_document",
    }
    (binary,) = re.findall(r"(\w+) bytea", original)
    assert ddl == {
        "drop trigger if exists record_revision on financial_metric_snapshot cascade",
        "drop function if exists append_revision() cascade",
        "drop trigger if exists frozen_file on announcement_document cascade",
        "drop function if exists guard_source() cascade",
        *(f"drop table if exists {table} cascade" for table in removed),
        "alter table announcement_document add column if not exists file_path text",
        f"alter table announcement_document drop column if exists {binary}",
    }
