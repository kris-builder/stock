"""Audit legacy in-place agent corrections and explicitly split them under owner locks."""
import argparse
import json
import os

import psycopg
from psycopg.rows import dict_row

from .memory_store import MemoryStore, _fingerprint

AFFECTED = """
    SELECT d.*, r.prev_content AS confirmed_content, old.version AS confirmed_version,
           old.source_entry_id AS confirmed_source, e.conversation_id AS confirmed_conversation
    FROM memory_document d
    JOIN LATERAL (
        SELECT * FROM memory_revision WHERE memory_id=d.id ORDER BY version DESC LIMIT 1
    ) r ON true
    LEFT JOIN LATERAL (
        SELECT version, source_entry_id FROM memory_revision
        WHERE memory_id=d.id AND version<r.version AND new_status='confirmed'
        ORDER BY version DESC LIMIT 1
    ) old ON true
    LEFT JOIN chat_entry e ON e.id=old.source_entry_id
    WHERE d.status='candidate' AND d.base_memory_id IS NULL
      AND r.action='update' AND r.actor='agent' AND r.prev_status='confirmed'
    ORDER BY d.owner_id, d.id
"""


def recover(conn, apply):
    store = MemoryStore(None, None, None, None)
    if not apply:
        conn.execute("SET TRANSACTION READ ONLY")
    rows = conn.execute(AFFECTED).fetchall()
    if apply and rows:
        owners = sorted({row["owner_id"] for row in rows})
        for owner in owners:
            store.lock(conn, owner)
        rows = [row for row in conn.execute(AFFECTED) if row["owner_id"] in owners]
    reports = []
    for row in rows:
        owner, original = row["owner_id"], row["confirmed_content"]
        report = {"owner_id": owner, "id": row["id"], "confirmed_content": original,
                  "confirmed_version": row["confirmed_version"] or row["version"] - 1,
                  "proposal": row["content"], "proposal_version": row["version"]}
        reports.append(report)
        if not apply:
            continue
        _, sources, hashes, texts = store.revoked(conn, owner)
        if (not original or str(row["confirmed_source"]) in sources or _fingerprint(original) in hashes
                or store.redact(original, texts) != original):
            raise ValueError(f"Missing or revoked original for {row['id']}")
        if row["kind"] == "profile":
            store._check_profile_budget(original)
            if store._profile(conn, owner):
                raise ValueError(f"Another profile already exists for {row['id']}")
        base = conn.execute("""
            UPDATE memory_document SET status='confirmed', version=version+1, content=%s,
                content_hash=%s, source_entry_id=%s, source_conversation_id=%s, updated_at=clock_timestamp()
            WHERE id=%s AND owner_id=%s RETURNING *
            """, (original, _fingerprint(original), row["confirmed_source"], row["confirmed_conversation"],
                  row["id"], owner)).fetchone()
        store._revision(conn, base, row, "confirm", "user", "Explicit recovery of legacy agent demotion")
        proposal = store._create(conn, owner, "agent", row, row["source_conversation_id"],
                                 row["source_entry_id"], base=base)
        report.update(base_version=base["version"], candidate_id=proposal["id"])
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        reports = recover(conn, args.apply)
    print(json.dumps(reports, default=str))


if __name__ == "__main__":
    main()
