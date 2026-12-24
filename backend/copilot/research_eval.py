"""Offline replay of structured proposals and everyday chat."""

import argparse
import json
from datetime import datetime
from math import ceil
from pathlib import Path
from time import perf_counter

from .evidence import REFUSAL, publish_text, supported_claim


def replay(case):
    claim = case["claim"]
    if not claim:
        text, _ = publish_text(case["question"], case["draft"], [], None)
        return ([] if text == REFUSAL else [text]), None
    end = datetime.fromisoformat(case["as_of"])
    sources = [s for s in case["evidence"] if supported_claim(dict(claim, value=s.get("value")), s, end)]
    if len({s["value"] for s in sources}) != 1:
        return [], None
    source = min(sources, key=lambda s: datetime.fromisoformat(s["published_at"]))
    if not supported_claim(claim, source, end):
        return [], None
    return [claim["value"]], source


def ratio(n, d):
    return {"numerator": n, "denominator": d, "rate": n / d if d else "N/A"}


def evaluate(cases):
    timings = []
    failures = []
    facts = hits = expected = located = grounded = correct = answerable = missed = 0
    for case in cases:
        start = perf_counter()
        actual, source = replay(case)
        timings.append((perf_counter() - start) * 1000)
        wanted = case["expected_facts"]
        correct += bool(not actual) == case["should_refuse"]
        if case["claim"]:
            facts += len(actual)
            expected += len(wanted)
            hits += len(set(actual) & set(wanted))
            grounded += sum(v in wanted and source is not None for v in actual)
            located += int(bool(source and source.get("locator") and source.get("source_url")))
            answerable += bool(wanted)
            missed += bool(wanted and not actual)
        if actual != wanted:
            failures.append(
                {"id": case["id"], "question": case["question"], "expected": wanted, "actual": actual}
            )
    timings.sort()

    def percentile(q):
        return timings[ceil(q * len(timings)) - 1] if timings else "N/A"

    return {
        "cases": len(cases),
        "grounded_fact_rate": ratio(grounded, facts),
        "citation_locatable_rate": ratio(located, facts),
        "refusal_accuracy": ratio(correct, len(cases)),
        "fact_recall": ratio(hits, expected),
        "false_refusal_rate": ratio(missed, answerable),
        "model_calls": 0,
        "tokens": 0,
        "cost_usd": 0,
        "p50_ms": percentile(0.5),
        "p95_ms": percentile(0.95),
        "failures": failures,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path(__file__).parent / "evals" / "golden_05b.json")
    result = evaluate(json.loads(parser.parse_args().dataset.read_text(encoding="utf8")))
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(bool(result["failures"]))
