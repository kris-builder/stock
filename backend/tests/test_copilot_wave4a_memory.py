"""Wave 4A tests: 2+1 memo memory, Dreaming v2, Episode hybrid search, rotation, and closed-range history."""
# ruff: noqa: F811
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from test_copilot_p4_wave1 import CatalogFixture, stack  # noqa: F401

from backend.copilot.embeddings import VECTOR_DIMENSIONS
from backend.copilot.mcp_server import ToolExecutionContext
from backend.copilot.memory_store import _cursor_key, _fingerprint
from backend.copilot.service import CopilotService

ROOT = "/api/copilot/memory"


class FakeEmbeddings:
    def __init__(self):
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.001] * VECTOR_DIMENSIONS
            if "宁德" in text or "电池" in text or "产能" in text:
                vec[0] = 1.0
                vec[1] = 0.05
            elif "茅台" in text or "白酒" in text or "现金流" in text:
                vec[0] = 0.05
                vec[1] = 1.0
            else:
                vec[2] = 1.0
            vectors.append(vec)
        return vectors


class FakeReranker:
    def __init__(self, target_substring: str):
        self.target_substring = target_substring
        self.calls: list[tuple[str, list[str], int]] = []

    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]:
        self.calls.append((query, list(documents), top_n))
        scored = [
            (idx, 0.99 if self.target_substring in doc else 0.10 - idx * 0.01)
            for idx, doc in enumerate(documents)
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[:top_n]


def close_turn(service, conversation: str, turn: str, message: str, reply: str = "收到"):
    chat = service.chat_store
    result = chat.begin_turn(conversation, turn, message, None, None)
    chat.append(conversation, turn, "assistant_final", reply)
    return result


def read_cursor(service, conversation: str) -> dict:
    with service.database.connect() as conn:
        row = conn.execute(
            "SELECT value_json FROM kv_cache WHERE key=%s",
            (_cursor_key(conversation),),
        ).fetchone()
    return row["value_json"] if row else {}


def test_memo_2plus1_direct_write_sensitive_words_undo_and_delete(stack):
    client, service, *_ = stack
    service.ready()

    # Financial / personal terms take effect immediately without blacklist or candidate gate.
    sensitive_text = "我的持仓仓位上限 30%，单票最大亏损容忍 8%，严格执行风控纪律"
    resp = client.post(ROOT, json={"kind": "core", "title": "风控纪律", "content": sensitive_text})
    assert resp.status_code == 201
    core = resp.json()
    assert core["status"] == "confirmed"
    assert core["content"] == sensitive_text
    assert core["can_undo"] is False
    assert core["prev_content"] is None

    # Agent writes with sensitive terms also take effect immediately.
    service.chat_store.begin_turn("memo", "t1", "记一下我的持仓仓位和风控底线", None, None)
    agent_ctx = ToolExecutionContext("memo", "t1", 0, tool_call_id="call-1")
    agent_row = service.memory_store.write(
        "create",
        {"kind": "core", "category": "risk", "content": "单行业持仓不超过 40%，避免高杠杆亏损"},
        context=agent_ctx,
    )
    service.chat_store.append("memo", "t1", "assistant_final", "收到")
    assert agent_row["status"] == "confirmed"
    assert agent_row["source_channel"] == "agent"

    # Profile stays unique; creating a second profile updates in place and keeps prev_content.
    p1 = client.post(ROOT, json={"kind": "profile", "content": "偏好表格对比与简短结论"}).json()
    p2 = client.post(ROOT, json={"kind": "profile", "content": "偏好表格对比、附原始日期与现金流"}).json()
    assert p1["id"] == p2["id"]
    assert p2["version"] == 2
    assert p2["prev_content"] == "偏好表格对比与简短结论"
    assert p2["can_undo"] is True

    # Single-step undo restores prev_content.
    undone = client.post(f"{ROOT}/{p2['id']}/undo")
    assert undone.status_code == 200
    assert undone.json()["content"] == "偏好表格对比与简短结论"
    assert undone.json()["prev_content"] == "偏好表格对比、附原始日期与现金流"

    # Undo on a never-edited entry returns 409 NOTHING_TO_UNDO.
    assert client.post(f"{ROOT}/{core['id']}/undo").status_code == 409

    # PATCH updates directly, keeps prev_content, and DELETE retires the row.
    patched = client.patch(f"{ROOT}/{core['id']}", json={"content": "新风控：单票仓位上限 25%"})
    assert patched.status_code == 200
    assert patched.json()["prev_content"] == sensitive_text
    assert patched.json()["can_undo"] is True

    deleted = client.delete(f"{ROOT}/{core['id']}")
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert client.delete(f"{ROOT}/{core['id']}").status_code == 404

    # Compatibility /forget endpoint also retires the row; retired approval endpoints are gone.
    assert client.post(f"{ROOT}/{agent_row['id']}/forget").status_code == 200
    assert client.get(f"{ROOT}/{p2['id']}/merge-preview").status_code == 404
    assert client.post(f"{ROOT}/{p2['id']}/confirm", json={}).status_code == 404
    assert client.post(f"{ROOT}/{p2['id']}/reject", json={}).status_code == 404


def test_migration_012_migrates_legacy_tables_and_rows(stack):
    db = stack[1].database
    with db.connect() as conn:
        conn.execute("CREATE TABLE copilot_schema_migration(version text PRIMARY KEY)")
        for path in sorted(Path("backend/copilot/migrations").glob("*.sql")):
            if path.name.startswith("012_"):
                break
            conn.execute(path.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO copilot_schema_migration VALUES (%s)", (path.name,))
        parent_id = conn.execute(
            """
            INSERT INTO memory_document
                (kind, status, content, content_hash, day_date, source_channel, forgotten_at)
            VALUES
              ('core', 'forgotten', 'legacy forgotten parent', %s, NULL, 'user', clock_timestamp())
            RETURNING id
            """,
            (_fingerprint("legacy forgotten parent"),),
        ).fetchone()["id"]
        conn.execute(
            """
            INSERT INTO memory_document
                (kind, status, content, content_hash, day_date, source_channel, forgotten_at,
                 base_memory_id, base_version)
            VALUES
              ('daily', 'confirmed', 'legacy daily note', %s, '2026-10-01', 'user', NULL, NULL, NULL),
              ('core', 'candidate', 'legacy candidate core', %s, NULL, 'dreaming', NULL, %s, 1),
              ('profile', 'confirmed', 'active profile', %s, NULL, 'user', NULL, NULL, NULL),
              ('profile', 'candidate', 'duplicate candidate profile', %s, NULL, 'dreaming', NULL, NULL, NULL)
            """,
            (
                _fingerprint("legacy daily note"),
                _fingerprint("legacy candidate core"),
                parent_id,
                _fingerprint("active profile"),
                _fingerprint("duplicate candidate profile"),
            ),
        )
        conn.execute(
            """
            INSERT INTO memory_consolidation_cursor
                (conversation_id, last_processed_seq, cursor_version, handoff_draft_json, last_run_status)
            VALUES ('conv-legacy', 12, 3, '{"summary":"legacy draft"}'::jsonb, 'ok')
            """
        )

    assert db.migrate() == ["012_wave4_schema_slimming.sql", "013_phase6a_memory_bitemporal.sql"]

    with db.connect() as conn:
        rows = conn.execute("SELECT kind, status, content, seq_ranges FROM memory_document ORDER BY content").fetchall()
        assert {(r["kind"], r["status"], r["content"]) for r in rows} == {
            ("episode", "confirmed", "legacy daily note"),
            ("core", "confirmed", "legacy candidate core"),
            ("profile", "confirmed", "active profile"),
        }
        migrated_cursor = conn.execute(
            "SELECT value_json FROM kv_cache WHERE key=%s",
            (_cursor_key("conv-legacy"),),
        ).fetchone()
        assert migrated_cursor is not None
        assert migrated_cursor["value_json"]["last_processed_seq"] == 12
        assert migrated_cursor["value_json"]["handoff_draft_json"] == {"summary": "legacy draft"}
        schema = conn.execute("SELECT current_schema() AS s").fetchone()["s"]
        for dropped in ("memory_revision", "epoch_memory_snapshot", "memory_consolidation_cursor"):
            assert conn.execute("SELECT to_regclass(%s) AS tbl", (f"{schema}.{dropped}",)).fetchone()["tbl"] is None


def test_dreaming_v2_debounce_prewarm_failure_and_structured_outputs(stack, monkeypatch):
    _, service, *_ = stack
    service.ready()
    memory = service.memory_store
    conv = "dream-v2"

    now = datetime(2026, 11, 5, 10, 0, tzinfo=UTC)
    service.chat_store.now_fn = lambda: now
    memory.now_fn = lambda: now

    # Seed an existing core memory so Dreaming can reconcile against it.
    existing_core = memory.write("create", {"kind": "core", "title": "旧规则", "content": "只看 PE 不看现金流"})
    to_delete = memory.write("create", {"kind": "core", "title": "临时关注", "content": "临时跟踪某概念股"})

    # Add 4 closed turns on the same day.
    for i in range(1, 5):
        close_turn(service, conv, f"t{i}", f"深度讨论宁德时代海外产能第 {i} 轮", f"第 {i} 轮结论")

    # Immediately after chat (0 min idle), non-force Dreaming stays idle.
    called = []
    memory.dreaming_llm = lambda data: (called.append(data), {"handoff_draft": "ok"})[1]
    assert memory.dreaming(conv) == {"status": "idle"}
    assert not called

    # Advance clock by 31 minutes -> debounce satisfied (30m + 4 turns).
    now = now + timedelta(minutes=31)

    # First test invalid output / cross-day seq_range failure never advances cursor.
    memory.dreaming_llm = lambda data: {"handoff_draft": "ok", "episodes": [
        {"title": "坏区间", "content": "非法倒置区间", "seq_ranges": [[5, 2]]}
    ]}
    failed = memory.dreaming(conv)
    assert failed["status"] == "failed"
    assert read_cursor(service, conv)["last_processed_seq"] == 0
    assert memory.dreaming(conv)["status"] == "cooldown"

    # Clear cooldown and run full structured Dreaming v2 output.
    service.cache.delete(f"cooldown:dreaming:{conv}")
    long_handoff = "完整重写交接稿：" + ("宁德时代海外工厂爬坡与自由现金流分析要点；" * 45)
    assert len(long_handoff) > 600

    observed: list[dict] = []

    def dream_model(data: dict) -> dict:
        observed.append(data)
        return {
            "handoff_draft": long_handoff,
            "profile_core_ops": [
                {"op": "add", "kind": "profile", "title": "研究风格", "content": "偏好自由现金流与产能利用率数据"},
                {
                    "op": "update", "kind": "core", "memory_id": existing_core["id"],
                    "title": "估值与现金流", "content": "PE 与自由现金流并重",
                },
                {"op": "delete", "kind": "core", "memory_id": to_delete["id"]},
            ],
            "episodes": [
                {
                    "title": "宁德时代海外产能深聊",
                    "content": "结论：匈牙利基地产能爬坡决定 2027 毛利率中枢，关键数字为 40GWh。",
                    "seq_ranges": [[1, 8]],
                    "category": "research_decision",
                }
            ],
        }

    memory.dreaming_llm = dream_model
    ok = memory.dreaming(conv)
    assert ok == {"status": "ok", "last_processed_seq": 8}
    assert len(observed) == 1
    assert {"prior_handoff_draft", "existing_memories", "turns", "epoch_seq"} <= set(observed[0])
    assert any(m["id"] == existing_core["id"] for m in observed[0]["existing_memories"])

    # Full handoff rewrite preserved (>600 chars, not truncated at 600).
    draft = read_cursor(service, conv)["handoff_draft_json"]
    assert len(draft["summary"]) > 600
    assert draft["summary"] == long_handoff

    # Verify profile_core_ops applied directly and episode stored with seq_ranges.
    items = memory.search()["items"]
    by_kind = {k: [it for it in items if it["kind"] == k] for k in ("profile", "core", "episode")}
    assert len(by_kind["profile"]) == 1
    assert "自由现金流" in by_kind["profile"][0]["content"]
    assert [it["content"] for it in by_kind["core"]] == ["PE 与自由现金流并重"]
    assert by_kind["core"][0]["can_undo"] and "prev_content" not in by_kind["core"][0]
    archived = {
        row["content"] for row in memory.search(kind="core", include_historical=True)["items"] if row["invalid_at"]
    }
    assert archived == {existing_core["content"], to_delete["content"]}
    assert len(by_kind["episode"]) == 1
    assert by_kind["episode"][0]["seq_ranges"] == [[1, 8]]

    # Test cross-day seq_range rejection when turns span two Shanghai days.
    now = datetime(2026, 11, 6, 10, 0, tzinfo=UTC)
    close_turn(service, conv, "t5", "次日继续聊宁德时代", "次日结论")
    now = datetime(2026, 11, 7, 10, 0, tzinfo=UTC)
    close_turn(service, conv, "t6", "第三天补充", "第三天结论")

    memory.dreaming_llm = lambda data: {
        "handoff_draft": "尝试跨天合并",
        "episodes": [{"title": "跨天硬合", "content": "不应允许", "seq_ranges": [[9, 12]]}],
    }
    rejected = memory.dreaming(conv, force=True)
    assert rejected["status"] == "failed"
    assert read_cursor(service, conv)["last_processed_seq"] == 8

    # Test 75% near-limit prewarm triggers ONCE per epoch even with <4 turns and 0 idle time.
    conv_prewarm = "dream-prewarm"
    service.cache.delete(f"cooldown:dreaming:{conv_prewarm}")
    now = datetime(2026, 11, 8, 10, 0, tzinfo=UTC)
    close_turn(service, conv_prewarm, "p1", "A" * 400, "B" * 400)
    prewarm_calls = []
    memory.dreaming_llm = lambda data: (prewarm_calls.append(data), {"handoff_draft": "预热交接稿"})[1]
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "100")
    monkeypatch.setenv("COPILOT_DREAMING_TRIGGER_RATIO", "0.75")
    assert memory.dreaming(conv_prewarm)["status"] == "ok"
    assert len(prewarm_calls) == 1
    assert read_cursor(service, conv_prewarm)["handoff_draft_json"]["near_limit_prewarmed"] is True

    # Adding 1 more turn at 0 idle minutes does NOT re-trigger prewarm a second time in the same epoch.
    close_turn(service, conv_prewarm, "p2", "C" * 50, "D" * 50)
    assert memory.dreaming(conv_prewarm)["status"] == "idle"
    assert len(prewarm_calls) == 1


def test_episode_hybrid_search_rerank_and_fts_fallback(stack, monkeypatch):
    _, service, *_ = stack
    service.ready()
    memory = service.memory_store

    # Service wires memory_store.embeddings independently of COPILOT_ANNOUNCEMENT_RAG_ENABLED.
    monkeypatch.setenv("EMBEDDING_API_KEY", "test-embed-key")
    monkeypatch.delenv("COPILOT_ANNOUNCEMENT_RAG_ENABLED", raising=False)
    probe = CopilotService(service.database.url, catalog_source=CatalogFixture())
    try:
        assert probe.memory_store.embeddings is not None
        assert probe.announcements.embeddings is None
    finally:
        probe.close()

    # 1. With embeddings + reranker: only episodes get embedded; hybrid retrieval + rerank works.
    fake_emb = FakeEmbeddings()
    fake_rerank = FakeReranker("自由现金流")
    memory.embeddings = fake_emb
    memory.reranker = fake_rerank

    memory.write("create", {"kind": "profile", "content": "长期主义投资者"})
    memory.write("create", {"kind": "core", "content": "关注自由现金流与毛利率"})
    assert len(fake_emb.calls) == 0  # profile/core are never embedded

    ep1 = memory.write(
        "create",
        {
            "kind": "episode",
            "title": "宁德时代海外扩张复盘",
            "content": "讨论匈牙利电池产能与欧洲订单进度，预计 40GWh 达产。",
            "seq_ranges": [[10, 16]],
        },
    )
    ep2 = memory.write(
        "create",
        {
            "kind": "episode",
            "title": "茅台估值与自由现金流讨论",
            "content": "重点拆解茅台自由现金流、批价与分红率。",
            "seq_ranges": [[20, 26]],
        },
    )
    assert len(fake_emb.calls) == 2

    res = memory.search(query="电池产能", kind="episode", limit=5)
    assert res["retrieval_mode"] == "hybrid"
    assert res["reranked"] is True
    assert res["items"][0]["id"] == ep2["id"]  # reranker promoted 自由现金流 item
    assert res["items"][0]["seq_ranges"] == [[20, 26]]
    assert "can_undo" in res["items"][0] and "prev_content" not in res["items"][0]

    # Without reranker, semantic cosine distance ranks 电池产能 episode #1.
    memory.reranker = None
    sem = memory.search(query="海外电池产能", kind="episode", limit=5)
    assert sem["retrieval_mode"] == "hybrid"
    assert sem["reranked"] is False
    assert sem["items"][0]["id"] == ep1["id"]

    # 2. Without embeddings key: seamlessly falls back to PostgreSQL FTS + substring.
    memory.embeddings = None
    fts = memory.search(query="匈牙利电池产能", kind="episode", limit=5)
    assert fts["retrieval_mode"] == "fts_only"
    assert [it["id"] for it in fts["items"]] == [ep1["id"]]


def test_epoch_rotation_cold_cache_and_closed_range_history_readback(stack, monkeypatch):
    _, service, *_ = stack
    service.ready()
    chat = service.chat_store
    memory = service.memory_store
    conv = "rotation-history"

    memory.write("create", {"kind": "profile", "content": "注重确定性指标"})
    memory.write("create", {"kind": "core", "content": "避免追高概念股"})

    base_time = datetime(2026, 11, 10, 2, 0, tzinfo=UTC)
    chat.now_fn = lambda: base_time
    memory.now_fn = lambda: base_time

    close_turn(service, conv, "t1", "第一轮：拆解宁德时代三季报营收", "第一轮答复：营收同比稳健")
    close_turn(service, conv, "t2", "第二轮：继续对比比亚迪毛利率", "第二轮答复：毛利率保持 20% 以上")

    # Prewarm a long handoff draft (>600 chars) in kv_cache.
    long_draft = "预热续聊交接：" + ("宁德时代三季报与比亚迪毛利率对比核心数字；" * 35)
    memory.dreaming_llm = lambda data: {"handoff_draft": long_draft}
    assert memory.dreaming(conv, force=True)["status"] == "ok"

    # Set idle threshold to 1.5 hours (decimal) and min tokens to 10; hard max very high.
    monkeypatch.setenv("COPILOT_EPOCH_MAX_TOKENS", "999999")
    monkeypatch.setenv("COPILOT_EPOCH_IDLE_HOURS", "1.5")
    monkeypatch.setenv("COPILOT_EPOCH_IDLE_MIN_TOKENS", "10")

    # Only 1.0 hour idle -> MUST NOT rotate (preserve prefix cache).
    chat.now_fn = lambda: base_time + timedelta(hours=1)
    t3 = close_turn(service, conv, "t3", "一小时后追问现金流", "第三轮答复：经营现金流充沛")
    assert t3.epoch_rotated is False

    # 2.0 hours idle (>= 1.5h) AND tokens >= 10 -> MUST rotate, consuming kv_cache draft + tail fallback.
    chat.now_fn = lambda: base_time + timedelta(hours=3)
    t4 = chat.begin_turn(conv, "t4", "两小时后新问题", None, None)
    assert t4.epoch_rotated is True
    assert t4.epoch_seq > 0
    memory_msg = json.loads(t4.messages[1]["content"])
    assert memory_msg["type"] == "memory_context"
    assert memory_msg["profile"]["content"] == "注重确定性指标"
    handoff_msg = json.loads(t4.messages[2]["content"])
    assert len(handoff_msg["summary"]) > 600
    assert "宁德时代三季报与比亚迪毛利率对比核心数字" in handoff_msg["summary"]
    assert "现金流" in handoff_msg["summary"]  # uncovered tail turn appended

    # Deterministic search_chat_history returns `seq` which chains directly into read_chat_history.
    ctx = ToolExecutionContext(conv, "t4", t4.epoch_seq)
    hits = service.toolbox.execute("search_chat_history", {"query": "比亚迪毛利率"}, context=ctx).data["items"]
    assert len(hits) == 1
    hit = hits[0]
    assert isinstance(hit["seq"], int) and hit["seq"] >= 1
    assert hit["turn_id"] == "t2"

    # Closed interval read_chat_history(start_seq=1, end_seq=4) includes BOTH seq=1 and seq=4!
    closed_read = service.toolbox.execute(
        "read_chat_history", {"start_seq": 1, "end_seq": 4}, context=ctx
    ).data["items"]
    assert [row["seq"] for row in closed_read] == [1, 2, 3, 4]

    # Exact turn_id readback returns only turn t2 messages.
    by_turn = service.toolbox.execute(
        "read_chat_history", {"turn_id": "t2"}, context=ctx
    ).data["items"]
    assert len(by_turn) == 2
    assert {row["turn_id"] for row in by_turn} == {"t2"}
    assert [row["role"] for row in by_turn] == ["user", "assistant"]


def test_dreaming_stale_on_concurrent_memory_or_profile_edit(stack):
    _, service, *_ = stack
    service.ready()
    memory = service.memory_store
    conv = "dream-race"

    core = memory.write("create", {"kind": "core", "title": "纪律", "content": "旧纪律 v1"})
    close_turn(service, conv, "t1", "讨论仓位纪律", "记录完成")

    # 1. User modifies target core memory while Dreaming LLM is running -> commit aborts as stale.
    def race_update_core(data):
        memory.write("update", {"content": "用户最新纪律 v2"}, memory_id=core["id"])
        return {
            "handoff_draft": "不应落盘",
            "profile_core_ops": [{"op": "delete", "kind": "core", "memory_id": core["id"]}],
        }

    memory.dreaming_llm = race_update_core
    assert memory.dreaming(conv, force=True) == {"status": "stale"}
    assert read_cursor(service, conv)["last_processed_seq"] == 0
    items = memory.search(kind="core")["items"]
    assert len(items) == 1 and items[0]["content"] == "用户最新纪律 v2" and items[0]["version"] == 2

    # 2. User creates a profile concurrently while Dreaming plans to add a profile -> aborts as stale.
    def race_add_profile(data):
        memory.write("create", {"kind": "profile", "content": "用户刚手写的画像"})
        return {
            "handoff_draft": "也不应落盘",
            "profile_core_ops": [{"op": "add", "kind": "profile", "content": "旧模型推测画像"}],
        }

    memory.dreaming_llm = race_add_profile
    assert memory.dreaming(conv, force=True) == {"status": "stale"}
    assert read_cursor(service, conv)["last_processed_seq"] == 0
    profiles = memory.search(kind="profile")["items"]
    assert len(profiles) == 1 and profiles[0]["content"] == "用户刚手写的画像"


def test_dreaming_rejects_out_of_bounds_or_empty_episode_seq_ranges(stack):
    _, service, *_ = stack
    service.ready()
    memory = service.memory_store
    conv = "dream-bounds"

    # Turn has user_message (seq=1), tool_result (seq=2), assistant_final (seq=3).
    service.chat_store.begin_turn(conv, "t1", "分析宁德时代", None, None)
    service.chat_store.append(conv, "t1", "tool_result", '{"ok":true}', payload={"tool_name": "get_market_snapshot"})
    service.chat_store.append(conv, "t1", "assistant_final", "分析结论")

    for bad_range in ([[1, 99]], [[99, 120]], [[2, 2]]):
        service.cache.delete(f"cooldown:dreaming:{conv}")
        memory.dreaming_llm = lambda data, r=bad_range: {
            "handoff_draft": "不应推进",
            "episodes": [{"title": "越界", "content": "非法区间", "seq_ranges": r}],
        }
        assert memory.dreaming(conv, force=True)["status"] == "failed"
        assert read_cursor(service, conv)["last_processed_seq"] == 0


def test_episode_update_and_undo_clear_stale_embedding_when_unavailable(stack):
    _, service, *_ = stack
    service.ready()
    memory = service.memory_store
    memory.embeddings = FakeEmbeddings()

    ep = memory.write(
        "create",
        {
            "kind": "episode",
            "title": "宁德时代电池",
            "content": "初始电池产能讨论",
            "seq_ranges": [[1, 2]],
        },
    )
    with service.database.connect() as conn:
        assert conn.execute("SELECT embedding IS NOT NULL AS has_vec FROM memory_document WHERE id=%s", (ep["id"],)).fetchone()["has_vec"]

    # Disable embeddings and update episode -> stale vector MUST be cleared to NULL.
    memory.embeddings = None
    memory.write("update", {"content": "改写为完全不同的宏观利率讨论"}, memory_id=ep["id"])
    with service.database.connect() as conn:
        assert conn.execute("SELECT embedding IS NULL AS cleared FROM memory_document WHERE id=%s", (ep["id"],)).fetchone()["cleared"]

    # Re-enable embeddings, update again so a vector is stored, then disable embeddings and undo -> cleared to NULL.
    memory.embeddings = FakeEmbeddings()
    memory.write("update", {"content": "茅台白酒现金流讨论"}, memory_id=ep["id"])
    with service.database.connect() as conn:
        assert conn.execute("SELECT embedding IS NOT NULL AS has_vec FROM memory_document WHERE id=%s", (ep["id"],)).fetchone()["has_vec"]

    memory.embeddings = None
    memory.undo(ep["id"])
    with service.database.connect() as conn:
        assert conn.execute("SELECT embedding IS NULL AS cleared FROM memory_document WHERE id=%s", (ep["id"],)).fetchone()["cleared"]

