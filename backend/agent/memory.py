import json
from math import isfinite

from ..quant.strategy_store import new_id


METRIC_FIELDS = {
    "oos_sharpe": "sharpe_ratio",
    "oos_annualized_return": "annualized_return",
    "oos_excess_return": "excess_annualized_return",
    "max_drawdown": "max_drawdown",
    "win_rate": "win_rate",
    "turnover": "turnover_annualized",
}


def concise(text: str, limit: int = 400) -> str:
    return " ".join(text.split())[:limit]


def _metrics_vector(report, completed):
    gate = report.get("gate") or {}
    metrics = (report.get("walk_forward") or {}).get("oos_metrics", {})
    vector = {
        field: str(metrics[key]) if metrics.get(key) is not None else None
        for field, key in METRIC_FIELDS.items()
    }
    vector["robustness_passed"] = (report.get("robustness") or {}).get("passed") is True
    vector["gate_passed"] = completed and gate.get("passed") is True
    return vector


def persist_memory(db, run, completed, iteration, summary, payload, notes, now):
    # Unexpected failures and restarts can happen after a report was saved but
    # before the graph returned its state. Only recover evidence from this trial.
    if "report_id" not in payload:
        event = db.execute(
            "SELECT data_json FROM research_event WHERE run_id = ? AND event_type = 'backtest_completed' "
            "AND json_extract(data_json, '$.iteration') = ? ORDER BY sequence DESC LIMIT 1",
            (run["id"], iteration),
        ).fetchone()
        if event:
            payload = {**json.loads(event["data_json"])["payload"], **payload}
    report = {}
    if payload.get("report_id"):
        row = db.execute("SELECT payload_json FROM backtest_report WHERE id = ?", (payload["report_id"],)).fetchone()
        report = json.loads(row["payload_json"])

    vector = _metrics_vector(report, completed)
    sharpe = vector["oos_sharpe"]
    score = float(sharpe) if sharpe is not None else None
    if score is not None and not isfinite(score):
        score = None
    is_sota = False
    if vector["gate_passed"] and score is not None:
        best_score = db.execute("SELECT MAX(score) FROM research_memory WHERE is_sota = 1").fetchone()[0]
        is_sota = best_score is None or score > best_score
        if is_sota:
            db.execute("UPDATE research_memory SET is_sota = 0 WHERE is_sota = 1")

    hypothesis = concise(notes.get("hypothesis", "")) or concise(run["prompt"]) or "Evaluate the proposed strategy"
    reason = concise(notes.get("reason", "")) or f"Evaluate this research premise: {concise(run['prompt'], 300)}"
    observation = concise(summary, 220)
    if sharpe is not None:
        observation += f" (OOS Sharpe: {concise(sharpe, 20)}, max drawdown: {concise(vector['max_drawdown'] or 'unavailable', 20)})"
    model_observation = concise(notes.get("concise_observation", ""), 100)
    if model_observation:
        observation += f" Model note: {model_observation}"
    knowledge = concise(notes.get("concise_knowledge", ""))
    if not knowledge:
        if completed:
            knowledge = f"Use the gated result for '{hypothesis[:150]}' as a baseline for comparable trials."
        else:
            code = payload.get("last_failure_code", payload.get("code", "RESEARCH_FAILED"))
            knowledge = f"Before reusing '{hypothesis[:150]}', address {code}: {concise(summary, 150)}"

    db.execute(
        "INSERT INTO research_memory (id, run_id, strategy_id, version_id, hypothesis, reason, "
        "concise_observation, concise_knowledge, metrics_vector_json, score, is_sota, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id(), run["id"], payload.get("strategy_id"), payload.get("version_id"), hypothesis, reason,
         observation, knowledge, json.dumps(vector, allow_nan=False), score, is_sota, now),
    )


def list_memory(db, sota_only, limit, *, universe=None):
    filter_sql = "WHERE is_sota = 1" if sota_only else ""
    peer_order = ""
    params = []
    if universe:
        peer_order = """
            EXISTS (
                SELECT 1 FROM research_run AS run, json_each(run.universe_json) AS symbol
                WHERE run.id = memory.run_id AND symbol.value IN (SELECT value FROM json_each(?))
            ) DESC,
        """
        params.append(json.dumps(universe))
    params.append(limit)
    rows = db.execute(
        "SELECT id AS memory_id, run_id, strategy_id, version_id, hypothesis, reason, "
        "concise_observation, concise_knowledge, metrics_vector_json, is_sota, created_at "
        f"FROM research_memory AS memory {filter_sql} "
        f"ORDER BY {peer_order} created_at DESC, rowid DESC LIMIT ?", params,
    ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        item["metrics_vector"] = json.loads(item.pop("metrics_vector_json"))
        item["is_sota"] = bool(item["is_sota"])
        items.append(item)
    return items


def format_memory_context(recent, baseline, max_chars):
    sections = [
        ("Historical lessons", [item["concise_knowledge"] for item in recent]),
        ("Recent peer feedback", [item["concise_observation"] for item in recent]),
        ("Current SOTA baseline", [
            f"OOS Sharpe {baseline['metrics_vector']['oos_sharpe']}. {baseline['concise_knowledge']}",
        ] if baseline else []),
    ]
    # Reserve room for each section before allocating the remaining space to their contents.
    overhead = sum(len(title) + 2 for title, _ in sections) - 1
    if max_chars <= overhead:
        return ""
    remaining = max_chars - overhead
    body = ["\n".join(lines) for _, lines in sections]
    budgets = [min(len(content), remaining // len(sections)) for content in body]
    spare = remaining - sum(budgets)
    for index, content in enumerate(body):
        extra = min(len(content) - budgets[index], spare)
        budgets[index] += extra
        spare -= extra
    return "\n".join(
        title + "\n" + content[:budget]
        for (title, _), content, budget in zip(sections, body, budgets)
    )
