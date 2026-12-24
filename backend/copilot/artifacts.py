from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .chat_store import env_int
from .guardrails import _is_utf8_boundary, truncate_middle_utf8

logger = logging.getLogger(__name__)
ARTIFACT_ID = re.compile(r"art_[0-9a-f]{64}")
MARKDOWN_HEADING = re.compile(r"^#{1,3}[ \t]+(.+)$", re.MULTILINE)
ArtifactRefProvider = Callable[[], set[str]]


def paginate_utf8(raw: bytes, offset: int, limit: int) -> dict:
    start = min(offset, len(raw))
    while not _is_utf8_boundary(raw, start):
        start += 1
    end = min(start + limit, len(raw))
    while end > start and not _is_utf8_boundary(raw, end):
        end -= 1
    if end == start and start < len(raw):
        end += 1
        while not _is_utf8_boundary(raw, end):
            end += 1
    return {
        "content": raw[start:end].decode("utf-8"),
        "offset_bytes": start,
        "next_offset_bytes": end if end < len(raw) else None,
        "total_bytes": len(raw),
    }


def _json_object(content: str) -> dict:
    try:
        value = json.loads(content)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _json_preview(content: str) -> dict:
    data = _json_object(content)
    items = data.get("items")
    return {"sections": list(data)[:30], "items_count": len(items) if isinstance(items, list) else None}


def _financial_preview(content: str) -> dict:
    data = _json_object(content)
    metrics = data.get("metrics") or []
    latest = metrics[0] if isinstance(metrics, list) and metrics and isinstance(metrics[0], dict) else {}
    key_metrics = {key: value for key, value in latest.items() if key != "report_period"}
    if data.get("asset_type") == "etf":
        key_metrics = {
            key: values[:3] for key in ("top_holdings", "industry_allocation")
            if isinstance(values := data.get(key), list)
        }
    return {
        "symbol": data.get("symbol"),
        "report_period": latest.get("report_period") or data.get("report_period") or data.get("as_of"),
        "sections": list(data)[:30],
        "key_metrics": key_metrics,
    }


def _json_section(content: str, section: str) -> str | None:
    data = _json_object(content)
    return json.dumps(data[section], ensure_ascii=False) if section in data else None


def _markdown_section(content: str, section: str) -> str | None:
    headings = list(MARKDOWN_HEADING.finditer(content))
    for index, heading in enumerate(headings):
        if heading[1].strip() == section:
            end = headings[index + 1].start() if index + 1 < len(headings) else len(content)
            return content[heading.start():end]
    return None


@dataclass(frozen=True)
class PreviewerSpec:
    version: int
    summarize: Callable[[str], dict]
    section: Callable[[str, str], str | None]
    include_excerpt: bool = True


PREVIEWERS: dict[str, PreviewerSpec] = {
    "financial_metrics": PreviewerSpec(1, _financial_preview, _json_section, False),
    "json_default": PreviewerSpec(1, _json_preview, _json_section),
    "markdown_default": PreviewerSpec(
        1, lambda text: {"sections": [m[1].strip() for m in MARKDOWN_HEADING.finditer(text)][:30]},
        _markdown_section,
    ),
    "text_default": PreviewerSpec(1, lambda text: {}, lambda text, section: None),
}


def preview_output(content: str, tool_name: str, artifact_id: str) -> tuple[str, dict]:
    if tool_name == "get_financial_metrics" and _json_object(content):
        kind = "financial_metrics"
    elif content.lstrip().startswith(("{", "[")):
        kind = "json_default"
    elif MARKDOWN_HEADING.search(content):
        kind = "markdown_default"
    else:
        kind = "text_default"
    spec = PREVIEWERS[kind]
    limit = env_int("COPILOT_ARTIFACT_PREVIEW_MAX_BYTES", 4096)
    pointer = json.dumps({"artifact_id": artifact_id})
    summary = json.dumps({"artifact_id": artifact_id, **spec.summarize(content)}, ensure_ascii=False)
    if len(summary.encode()) > limit:
        summary = pointer
    if spec.include_excerpt and len(summary.encode()) + 1 < limit:
        summary += "\n" + truncate_middle_utf8(content, limit - len(summary.encode()) - 1)
    return truncate_middle_utf8(summary, limit), {"preview_type": kind, "preview_version": spec.version}


class ArtifactStore:
    def __init__(
        self, root: Path, providers: dict[str, ArtifactRefProvider],
        required_providers: tuple[str, ...],
    ):
        self.root = root
        self.providers = providers
        self.required_providers = required_providers
        self.ttl_seconds = env_int("COPILOT_ARTIFACT_TTL_DAYS", 30) * 86400
        self.grace_seconds = env_int("COPILOT_ARTIFACT_GC_GRACE_SECONDS", 3600)

    @contextmanager
    def _mutation_lock(self):
        """Serialize publication/touch with GC's final stat and unlink across processes."""
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".mutation.lock").open("a+b") as lock:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                yield

    def _path(self, artifact_id: str) -> Path:
        if not ARTIFACT_ID.fullmatch(artifact_id):
            raise ValueError("Invalid artifact ID")
        digest = artifact_id[4:]
        return self.root / digest[:2] / f"{digest}.blob"

    def put(self, content: str) -> str:
        raw = content.encode("utf-8")
        artifact_id = "art_" + hashlib.sha256(raw).hexdigest()
        path = self._path(artifact_id)
        with self._mutation_lock():
            if path.exists():
                os.utime(path, None)
                return artifact_id

            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".tmp-{uuid4().hex}.part")
            try:
                with temporary.open("xb") as handle:
                    handle.write(raw)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        return artifact_id

    def read(self, artifact_id: str) -> bytes:
        return self._path(artifact_id).read_bytes()

    def cleanup_expired(self) -> int:
        scan_started_at = time.time()
        if not set(self.required_providers).issubset(self.providers):
            logger.warning("Artifact cleanup skipped because a required reference provider is missing")
            return 0
        candidates = [
            *self.root.glob("*/.tmp-*.part"),
            *self.root.glob("*/*.blob"),
        ]
        try:
            protected = set().union(*(provider() for provider in self.providers.values()))
        except Exception:
            logger.exception("Artifact cleanup skipped because reference lookup failed")
            return 0
        if not candidates:
            return 0
        deleted = 0
        with self._mutation_lock():
            for path in candidates:
                temporary = path.name.startswith(".tmp-") and path.suffix == ".part"
                if not temporary:
                    artifact_id = f"art_{path.stem}"
                    if not ARTIFACT_ID.fullmatch(artifact_id) or artifact_id in protected:
                        continue
                max_age = self.grace_seconds if temporary else max(self.grace_seconds, self.ttl_seconds)
                try:
                    if path.stat().st_mtime < scan_started_at - max_age:
                        path.unlink()
                        deleted += 1
                except FileNotFoundError:
                    continue
                except OSError:
                    logger.warning("Could not clean up artifact file %s", path, exc_info=True)
        return deleted


def build_artifact_store(
    chat_store=None, *, root: Path | None = None, providers: dict[str, ArtifactRefProvider] | None = None,
    required_providers: tuple[str, ...] = ("chat_entry",),
) -> ArtifactStore:
    registered = dict(providers or {})
    if chat_store is not None:
        registered["chat_entry"] = chat_store.protected_artifact_ids
    return ArtifactStore(
        Path(root or os.getenv("COPILOT_ARTIFACT_DIR") or ".data/tool_artifacts"),
        registered, required_providers,
    )
