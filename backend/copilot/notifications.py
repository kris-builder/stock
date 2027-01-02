"""Lightweight in-app alert delivery, 24h deduplication, quiet hours, and deep-research escalation."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from .chat_store import env_int
from .market import SHANGHAI
from .tasks import missing, now, uid


def global_daily_limit() -> int:
    return env_int("COPILOT_NOTIFICATION_DAILY_LIMIT", 3, minimum=0)


def quiet_until(ts: datetime, prefs: dict | None = None) -> datetime | None:
    local = ts.astimezone(SHANGHAI)
    settings = prefs or {}
    start = time.fromisoformat(settings.get("quiet_start") or "22:00")
    end = time.fromisoformat(settings.get("quiet_end") or "08:00")
    if start == end:
        return None
    if start < end:
        if start <= local.time() < end:
            return datetime.combine(local.date(), end, SHANGHAI)
        return None
    if local.time() >= start:
        return datetime.combine(local.date() + timedelta(days=1), end, SHANGHAI)
    if local.time() < end:
        return datetime.combine(local.date(), end, SHANGHAI)
    return None


def _lock_notifications(conn) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('copilot:notifications', 0))")


def _day_bounds(ts: datetime) -> tuple[datetime, datetime]:
    start = ts.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def _serialize(row: dict) -> dict:
    return jsonable_encoder(row)


def deliver_or_defer(
    conn,
    watch: dict,
    event: dict,
    summary: str,
    ts: datetime | None = None,
) -> dict:
    """Persist one light alert with 24h deduplication, quiet-hour deferral, and Shanghai daily quota."""
    _lock_notifications(conn)
    instant = ts or now(conn)
    symbol = watch["symbol"]
    fingerprint = event["event_fingerprint"]
    until = quiet_until(instant, watch)
    day_start, day_end = _day_bounds(instant)
    per_symbol_limit = int(watch.get("daily_limit") if watch.get("daily_limit") is not None else 3)

    duplicate = conn.execute(
        """
        SELECT 1 FROM proactive_notification
        WHERE symbol = %s
          AND event_fingerprint = %s
          AND status IN ('delivered', 'deferred')
          AND COALESCE(delivered_at, created_at) > %s
        LIMIT 1
        """,
        (symbol, fingerprint, instant - timedelta(hours=24)),
    ).fetchone()

    status = "delivered"
    reason = "新动态轻提醒"
    deliver_after = None
    delivered_at = instant

    if duplicate:
        status = "suppressed"
        reason = "24小时内已提醒"
        delivered_at = None
    elif until is not None:
        status = "deferred"
        reason = "静默时段"
        deliver_after = until
        delivered_at = None
    else:
        counts = conn.execute(
            """
            SELECT
                count(*) AS total,
                count(*) FILTER (WHERE symbol = %s) AS per_symbol
            FROM proactive_notification
            WHERE delivered_at >= %s AND delivered_at < %s
            """,
            (symbol, day_start, day_end),
        ).fetchone()
        if counts["total"] >= global_daily_limit() or counts["per_symbol"] >= per_symbol_limit:
            status = "suppressed"
            reason = "达到当日上限"
            delivered_at = None

    payload = {
        **(event.get("detail") or {}),
        "watch_focus": watch.get("watch_focus") or "",
        "reason": reason,
    }
    row = conn.execute(
        """
        INSERT INTO proactive_notification (
            symbol, event_type, event_fingerprint, title, summary,
            source_url, source_title, status, deliver_after, delivered_at,
            payload_json, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            symbol,
            event["event_type"],
            fingerprint,
            event["title"],
            summary,
            event.get("source_url") or "",
            event.get("source_title") or "",
            status,
            deliver_after,
            delivered_at,
            Jsonb(payload),
            instant,
        ),
    ).fetchone()
    return _serialize(row)


def release(db, instant: datetime | None = None) -> int:
    """Release due deferred notifications once quiet hours end, respecting dedup and daily quota."""
    ts = instant or datetime.now(SHANGHAI)
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id FROM proactive_notification
            WHERE status = 'deferred' AND deliver_after <= %s
            ORDER BY created_at, id
            """,
            (ts,),
        ).fetchall()

    delivered = 0
    day_start, day_end = _day_bounds(ts)
    for item in rows:
        with db.connect() as conn:
            _lock_notifications(conn)
            row = conn.execute(
                """
                SELECT * FROM proactive_notification
                WHERE id = %s AND status = 'deferred' AND deliver_after <= %s
                FOR UPDATE
                """,
                (item["id"], ts),
            ).fetchone()
            if row is None:
                continue
            watch = conn.execute(
                "SELECT * FROM watchlist_item WHERE symbol = %s",
                (row["symbol"],),
            ).fetchone()
            if watch is None or not watch["alert_enabled"]:
                conn.execute(
                    "UPDATE proactive_notification SET status = 'suppressed', deliver_after = NULL WHERE id = %s",
                    (row["id"],),
                )
                continue
            until = quiet_until(ts, watch)
            if until is not None:
                conn.execute(
                    "UPDATE proactive_notification SET deliver_after = %s WHERE id = %s",
                    (until, row["id"]),
                )
                continue
            duplicate = conn.execute(
                """
                SELECT 1 FROM proactive_notification
                WHERE id <> %s
                  AND symbol = %s
                  AND event_fingerprint = %s
                  AND status = 'delivered'
                  AND delivered_at > %s
                LIMIT 1
                """,
                (row["id"], row["symbol"], row["event_fingerprint"], ts - timedelta(hours=24)),
            ).fetchone()
            if duplicate:
                conn.execute(
                    "UPDATE proactive_notification SET status = 'suppressed', deliver_after = NULL WHERE id = %s",
                    (row["id"],),
                )
                continue
            counts = conn.execute(
                """
                SELECT
                    count(*) AS total,
                    count(*) FILTER (WHERE symbol = %s) AS per_symbol
                FROM proactive_notification
                WHERE delivered_at >= %s AND delivered_at < %s
                """,
                (row["symbol"], day_start, day_end),
            ).fetchone()
            per_symbol_limit = int(watch["daily_limit"] if watch["daily_limit"] is not None else 3)
            if counts["total"] >= global_daily_limit() or counts["per_symbol"] >= per_symbol_limit:
                conn.execute(
                    "UPDATE proactive_notification SET status = 'suppressed', deliver_after = NULL WHERE id = %s",
                    (row["id"],),
                )
                continue
            conn.execute(
                """
                UPDATE proactive_notification
                SET status = 'delivered', deliver_after = NULL, delivered_at = %s
                WHERE id = %s
                """,
                (ts, row["id"]),
            )
            delivered += 1
    return delivered


def list_notifications(db, *, status: str = "delivered", limit: int = 20) -> dict:
    effective = (status or "delivered").strip()
    with db.connect() as conn:
        items = conn.execute(
            """
            SELECT * FROM proactive_notification
            WHERE status = 'delivered'
              AND dismissed_at IS NULL
              AND (%s = 'delivered' OR (%s = 'unread' AND read_at IS NULL))
            ORDER BY delivered_at DESC, id DESC
            LIMIT %s
            """,
            (effective, effective, limit),
        ).fetchall()
        unread = conn.execute(
            """
            SELECT count(*) AS n FROM proactive_notification
            WHERE status = 'delivered'
              AND dismissed_at IS NULL
              AND read_at IS NULL
            """
        ).fetchone()["n"]
    return {"items": [_serialize(row) for row in items], "unread_count": unread}


def mark_read(db, nid: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            """
            UPDATE proactive_notification
            SET read_at = COALESCE(read_at, clock_timestamp())
            WHERE id = %s AND status = 'delivered'
            RETURNING *
            """,
            (uid(nid),),
        ).fetchone()
    if row is None:
        missing()
    return _serialize(row)


def dismiss(db, nid: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            """
            UPDATE proactive_notification
            SET dismissed_at = COALESCE(dismissed_at, clock_timestamp())
            WHERE id = %s AND status = 'delivered'
            RETURNING *
            """,
            (uid(nid),),
        ).fetchone()
    if row is None:
        missing()
    return _serialize(row)


def trigger_deep_research(
    service,
    nid: str,
    *,
    owner: str = "default",
    key: str | None = None,
) -> dict:
    """Escalate one light notification card into a single deep stock-research task atomically."""
    from .research_budget import research_owner_lock

    parsed_id = uid(nid)
    with service.database.connect() as conn:
        preview = conn.execute(
            "SELECT * FROM proactive_notification WHERE id = %s",
            (parsed_id,),
        ).fetchone()
        if preview is None:
            missing()
        watch = conn.execute(
            "SELECT watch_focus FROM watchlist_item WHERE symbol = %s",
            (preview["symbol"],),
        ).fetchone()

    symbol = preview["symbol"]
    preview_payload = dict(preview["payload_json"] or {})
    focus = ((watch and watch["watch_focus"]) or preview_payload.get("watch_focus") or "").strip()
    objective = f"深度研判 {symbol} 动态：{preview['title']}"[:500]
    questions = [f"核验「{preview['title']}」的核心事实与影响"[:500]]
    if focus:
        questions.append(f"围绕关注要点评估：{focus}"[:500])
    questions.append("近期行情、财务表现与主要风险")

    # Resolve symbol outside the write transaction to keep DB lock hold time minimal.
    resolved = service.research._resolve_start_input(
        owner,
        {
            "symbol": symbol,
            "objective": objective,
            "questions": questions,
            "depth": "deep",
        },
    )

    reused_or_existing = True
    with service.database.connect() as conn:
        research_owner_lock(conn, owner)
        row = conn.execute(
            "SELECT * FROM proactive_notification WHERE id = %s FOR UPDATE",
            (parsed_id,),
        ).fetchone()
        if row is None:
            missing()

        payload = dict(row["payload_json"] or {})
        existing_task_id = payload.get("task_id")

        if row["report_id"] is not None:
            return {
                "notification_id": str(row["id"]),
                "symbol": symbol,
                "task_id": existing_task_id,
                "report_id": str(row["report_id"]),
                "status": "completed",
            }

        if existing_task_id:
            task = conn.execute(
                """
                SELECT id, status, published_report_id
                FROM background_task
                WHERE id = %s AND owner_id = %s
                """,
                (uid(existing_task_id), owner),
            ).fetchone()
            if task is not None:
                if task["published_report_id"] is not None:
                    conn.execute(
                        "UPDATE proactive_notification SET report_id = %s WHERE id = %s",
                        (task["published_report_id"], parsed_id),
                    )
                    return {
                        "notification_id": str(row["id"]),
                        "symbol": symbol,
                        "task_id": str(task["id"]),
                        "report_id": str(task["published_report_id"]),
                        "status": task["status"],
                    }
                if task["status"] in ("pending", "running"):
                    return {
                        "notification_id": str(row["id"]),
                        "symbol": symbol,
                        "task_id": str(task["id"]),
                        "report_id": None,
                        "status": task["status"],
                    }

        # Atomically create/reuse background_task (carrying notification_id) AND bind payload_json.task_id
        # before commit so concurrent clicks never double-dispatch and fast completion never misses backfill.
        started = service.research.start_in_tx(
            conn,
            owner,
            resolved,
            notification_id=parsed_id,
        )
        task_id = str(started["task_id"])
        reused_or_existing = bool(started.get("reused"))
        task_row = conn.execute(
            "SELECT published_report_id FROM background_task WHERE id = %s",
            (uid(task_id),),
        ).fetchone()
        report_id = task_row["published_report_id"] if task_row else None
        payload["task_id"] = task_id
        conn.execute(
            """
            UPDATE proactive_notification
            SET report_id = COALESCE(%s, report_id),
                payload_json = %s
            WHERE id = %s
            """,
            (report_id, Jsonb(payload), parsed_id),
        )

    if not reused_or_existing:
        service.tasks.wake()

    return {
        "notification_id": str(parsed_id),
        "symbol": symbol,
        "task_id": task_id,
        "report_id": str(report_id) if report_id else None,
        "status": "completed" if report_id else "queued",
    }
