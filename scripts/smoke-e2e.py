import argparse
from datetime import datetime, timezone
import json
from time import monotonic

import httpx


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_status(response, expected, label):
    require(response.status_code == expected, f"{label}: expected HTTP {expected}, got {response.status_code}")


def check_default(client, args):
    check_status(client.get("/openapi.json"), 200, "OpenAPI")

    response = client.get("/api/v1/market/bars", params={
        "symbol": args.symbol,
        "start_date": args.start_date,
        "end_date": args.end_date,
        "adjust": "qfq",
    })
    check_status(response, 200, "Market bars")
    bars = response.json().get("bars")
    require(isinstance(bars, list) and bars, "Market bars: expected a non-empty bars list")
    print(f"Market bars: {len(bars)}")

    response = client.get("/api/v1/strategies")
    check_status(response, 200, "Strategies")
    require(isinstance(response.json().get("items"), list), "Strategies: expected an items list")

    response = client.get("/api/v1/paper/portfolios")
    check_status(response, 200, "Paper portfolios")
    portfolios = response.json()
    if isinstance(portfolios, dict):
        portfolios = portfolios.get("items")
    require(isinstance(portfolios, list), "Paper portfolios: expected a list or an items list")


def check_debate(client, args):
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    response = client.post(
        "/api/v1/risk/debates",
        headers={"Idempotency-Key": f"smoke-e2e-{args.as_of_date}-{timestamp}"},
        json={"symbols": [args.symbol], "as_of_date": args.as_of_date},
    )
    check_status(response, 202, "Risk debate creation")
    debate_id = response.json().get("debate_id")
    require(isinstance(debate_id, str) and debate_id, "Risk debate: missing debate_id")

    deadline = monotonic() + 90
    modes = {}
    event = ""
    data = []
    with client.stream("GET", f"/api/v1/risk/debates/{debate_id}/stream", timeout=90) as response:
        check_status(response, 200, "Risk debate stream")
        for line in response.iter_lines():
            require(monotonic() < deadline, "Risk debate: timed out waiting for completion")
            if line.startswith("event:"):
                event = line[6:].lstrip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif not line:
                if event == "expert_opinion":
                    opinion = json.loads("\n".join(data))
                    modes[opinion["role"]] = opinion["payload"].get("mode")
                elif event == "debate_failed":
                    raise ValueError("Risk debate: server reported failure")
                elif event == "debate_completed":
                    overlay = json.loads("\n".join(data))["payload"]["overlay"]
                    require(overlay.get("overlay_id"), "Risk debate: missing overlay_id")
                    require(len(modes) == 4 and all(mode == "llm" for mode in modes.values()),
                            "Risk debate: expected four expert opinions in llm mode")
                    print("Risk debate: four LLM experts completed and produced an overlay")
                    return
                event = ""
                data.clear()
    raise ValueError("Risk debate: stream ended before completion")


def main():
    parser = argparse.ArgumentParser(description="Smoke-test the local StockQuant HTTP API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--symbol", default="510300.SH")
    parser.add_argument("--start-date", default="2024-01-02")
    parser.add_argument("--end-date", default="2025-12-31")
    parser.add_argument("--as-of-date", default="2025-12-31")
    parser.add_argument("--with-llm", action="store_true")
    args = parser.parse_args()

    try:
        with httpx.Client(base_url=args.base_url, timeout=10) as client:
            check_default(client, args)
            if args.with_llm:
                check_debate(client, args)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        parser.exit(1, f"Smoke check failed: {type(error).__name__}\n")
    except (json.JSONDecodeError, AttributeError, KeyError, TypeError):
        parser.exit(1, "Smoke check failed: unexpected response format\n")
    except ValueError as error:
        parser.exit(1, f"Smoke check failed: {error}\n")
    print("Smoke checks passed")


if __name__ == "__main__":
    main()
