import json
import logging
from concurrent.futures import Executor
from datetime import date
from decimal import Decimal
from typing import Annotated, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BeforeValidator, StringConstraints, ValidationError

from ..market.models import MarketError
from ..market.store import MarketStore
from ..quant.backtest import BacktestEvaluator, EvaluationInput, load_history
from ..quant.matching import ExecutionTerms
from ..quant.requests import StrategyVersionRequest
from ..quant.sandbox import SandboxRunner
from ..quant.strategy_store import StrategyStore
from .llm import LLMProvider
from .store import ResearchStore


LOGGER = logging.getLogger(__name__)
STRATEGIST = "Strategist"
SANDBOX = "SandboxValidator"
BACKTEST = "BacktestEvaluator"
REFLECTOR = "Reflector"
BENCHMARK = "510300.SH"
SANDBOX_ERRORS = {"SANDBOX_VIOLATION", "SANDBOX_TIMEOUT"}

SIGNAL_SANDBOX_GUIDANCE = """Keep signal code under 80 lines. Permitted imports: math, numpy, pandas,
and from quant_factors import compute_factors. compute_factors(history_df, factors=..., normalize=True)
returns a DataFrame with only the requested causal factor columns aligned to history_df.index.
It has no symbol or trade_date columns. Combine with df[col] = fac[col], or use
pd.concat([history_df[["symbol", "trade_date"]], fac], axis=1).
With normalize=False, MA_RATIO_N = mean(close, N) / close. A raw ratio below 1 means price
is above the moving average. With normalize=True, the returned values are expanding Z-scores.
Available factors include ROC_5/10/20/60, MA_RATIO_5/10/20/60, STD_10/20/60,
BETA_20, RSQR_20, RSV_20, RANK_20/60, CORR_10/20, SUMD_14, VMA_RATIO_5/20, KMID, and KLEN.
current_positions maps each symbol to an integer share count, not a weight.
The AST sandbox allows only imports and defs at module scope. Simple lambda expressions are allowed
inside functions. No default parameter values, *args, **kwargs, decorators, or names starting with _.
Do not use try/except, with, class, or raise. Do not call pivot, pivot_table, melt, stack,
unstack, list.sort, apply, bfill, iterrows, eval, or query.
Prefer sorted(...), append, extend, astype, assign, drop, merge, groupby, sort_values,
rolling, ewm, shift, pct_change, fillna, ffill, mean, std, rank, tail, iloc, and loc."""

STRATEGIST_PROMPT = f"""Design a daily A-share ETF signal. Return one raw JSON object without markdown
fences, with name, hypothesis,
code and params (an object of scalar values). Code must be valid Python and define
generate_target_weights(history_df, current_positions, params). history_df only contains bars
available through the signal date, with columns symbol, trade_date, open, high, low, close and volume.
Return a dict of target weights by supplied symbol with nonnegative weights summing to at most one.
Use only history, positions and params. Use no external data, I/O or network. Do not implement
execution or use future observations. Apply any feedback from the previous trial.
You may add a short economic reason and tentative concise_knowledge. Use research_memory
as historical evidence only, and do not claim measured results for the new proposal.
{SIGNAL_SANDBOX_GUIDANCE}"""

REFLECTOR_PROMPT = f"""Diagnose the failure of this ETF signal and give concise instructions for the next
candidate. Use the supplied sandbox or out-of-sample gate feedback. Preserve the universe and
signal interface. Use research_memory as historical evidence only. Do not bypass
execution constraints, the sandbox, or the gate. Return a raw JSON object with a concise feedback
string, without markdown fences.
{SIGNAL_SANDBOX_GUIDANCE}"""


OptionalNote = Annotated[str, BeforeValidator(lambda value: value if isinstance(value, str) else "")]


class Proposal(StrategyVersionRequest):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    hypothesis: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    reason: OptionalNote = ""
    concise_observation: OptionalNote = ""
    concise_knowledge: OptionalNote = ""


class ResearchState(TypedDict, total=False):
    run_id: str
    prompt: str
    universe: list[str]
    model_profile: str | None
    max_iterations: int
    iteration: int
    strategy_id: str
    version_id: str | None
    report_id: str | None
    trials: int
    code: str
    params: dict
    feedback: str
    failure: str
    failure_code: str
    retryable: bool
    passed: bool
    outcome: str
    research_memory: str
    memory_notes: dict[str, str]


class ResearchGraph:
    def __init__(
        self, research: ResearchStore, strategies: StrategyStore, sandbox: SandboxRunner,
        evaluator: BacktestEvaluator, llm: LLMProvider, market: MarketStore, market_reader: Executor,
        checkpointer: SqliteSaver,
    ):
        self.research = research
        self.strategies = strategies
        self.sandbox = sandbox
        self.evaluator = evaluator
        self.llm = llm
        self.market = market
        self.market_reader = market_reader
        graph = StateGraph(ResearchState)
        graph.add_node(STRATEGIST, self.strategist)
        graph.add_node(SANDBOX, self.validate_sandbox)
        graph.add_node(BACKTEST, self.backtest)
        graph.add_node(REFLECTOR, self.reflect)
        graph.add_edge(START, STRATEGIST)
        graph.add_conditional_edges(
            STRATEGIST, lambda state: REFLECTOR if state["failure"] else SANDBOX, [SANDBOX, REFLECTOR],
        )
        graph.add_conditional_edges(
            SANDBOX, lambda state: REFLECTOR if state["failure"] else BACKTEST, [BACKTEST, REFLECTOR],
        )
        graph.add_edge(BACKTEST, REFLECTOR)
        graph.add_conditional_edges(
            REFLECTOR, lambda state: STRATEGIST if state["outcome"] == "retry" else END, [STRATEGIST, END],
        )
        self.graph = graph.compile(checkpointer=checkpointer)

    def run(self, initial: ResearchState):
        run_id = initial["run_id"]
        if not self.research.claim(run_id):
            return
        try:
            initial = {
                **initial, "research_memory": self.research.build_memory_context(universe=initial["universe"]),
            }
            state = self.graph.invoke(
                initial, {"configurable": {"thread_id": run_id}, "recursion_limit": 16}, durability="sync",
            )
        except Exception:
            LOGGER.exception("Research graph failed for run %s", run_id)
            self.research.fail(run_id, "RESEARCH_EXECUTION_ERROR", "Research execution failed")
            return

        ids = {field: state.get(field) for field in ("strategy_id", "version_id", "report_id")}
        if state["outcome"] == "completed":
            event_type, summary = "run_completed", "Strategy passed the research gate"
            payload = {**ids, "status": "VERIFIED"}
        else:
            code = "MAX_ITERATIONS_REACHED" if state["retryable"] else state["failure_code"]
            event_type, summary = "run_failed", state["failure"]
            payload = {**ids, "code": code, "last_failure_code": state["failure_code"]}
        self.research.finish(
            run_id, event_type, REFLECTOR, state["iteration"], summary, payload, notes=state.get("memory_notes"),
        )

    def emit(self, state, event_type, node, summary, payload=None):
        self.research.emit(state["run_id"], event_type, node, state["iteration"], summary, payload)

    def complete(self, state, node, system, context):
        self.emit(state, "tool_called", node, "Request model completion", {"tool": "LLMProvider"})
        if state["research_memory"]:
            context = {**context, "research_memory": state["research_memory"]}
        completion = self.llm.complete(state["model_profile"], system=system, user=json.dumps(context, ensure_ascii=False))
        self.research.add_usage(state["run_id"], completion)
        return completion.content.strip()

    def strategist(self, state: ResearchState):
        current = {**state, "iteration": state.get("iteration", 0) + 1}
        self.emit(current, "node_started", STRATEGIST, "Form a strategy hypothesis")
        content = self.complete(current, STRATEGIST, STRATEGIST_PROMPT, {
            "prompt": state["prompt"], "universe": state["universe"], "feedback": state.get("feedback", ""),
            "previous_code": state.get("code"), "previous_params": state.get("params"),
        })
        content = content.replace("\r\n", "\n")
        if content.startswith(("```json\n", "```\n")) and content.endswith("```"):
            content = content.split("\n", 1)[1][:-3]
        reset = {
            "iteration": current["iteration"], "version_id": None, "report_id": None, "passed": False,
            "memory_notes": {},
        }
        try:
            proposal = Proposal.model_validate_json(content)
        except ValidationError:
            return {**reset, "failure": "Model output is missing a valid strategy proposal",
                    "failure_code": "INVALID_PROPOSAL", "retryable": True}

        self.emit(current, "tool_called", STRATEGIST, "Persist immutable strategy version", {"tool": "StrategyStore"})
        if "strategy_id" in state:
            version = self.strategies.add_version(state["strategy_id"], proposal.code, proposal.params)
        else:
            version = self.strategies.create(
                proposal.name, proposal.hypothesis, state["universe"], BENCHMARK, proposal.code, proposal.params,
            )
        trials = self.strategies.start_trial(version["strategy_id"], version["version_id"], True)
        return {
            **reset, "strategy_id": version["strategy_id"], "version_id": version["version_id"], "trials": trials,
            "code": proposal.code, "params": proposal.params, "failure": "", "failure_code": "", "retryable": True,
            "memory_notes": proposal.model_dump(include={"hypothesis", "reason", "concise_observation", "concise_knowledge"}),
        }

    def validate_sandbox(self, state: ResearchState):
        self.emit(state, "node_started", SANDBOX, "Validate signal code in the sandbox")
        self.emit(state, "tool_called", SANDBOX, "Open isolated signal session", {"tool": "SandboxRunner"})
        try:
            with self.sandbox.open(state["code"], state["universe"]):
                pass
        except MarketError as error:
            if error.code not in SANDBOX_ERRORS:
                raise
            self.strategies.abort_trial(state["strategy_id"], state["trials"])
            self.emit(state, "sandbox_result", SANDBOX, str(error), {"passed": False, "code": error.code})
            return {"failure": str(error), "failure_code": error.code}
        self.emit(state, "sandbox_result", SANDBOX, "Signal compiled in the sandbox", {"passed": True})
        return {}

    def backtest(self, state: ResearchState):
        self.emit(state, "node_started", BACKTEST, "Evaluate the strategy using walk-forward")
        strategy_id, version_id, trials = state["strategy_id"], state["version_id"], state["trials"]
        self.emit(state, "tool_called", BACKTEST, "Load synced daily bars", {"tool": "MarketStore"})
        try:
            market = self.market_reader.submit(
                load_history, self.market, state["universe"], BENCHMARK, date.min, date.max,
            ).result()
            self.emit(state, "tool_called", BACKTEST, "Run deterministic backtest", {"tool": "BacktestEvaluator"})
            result = self.evaluator.evaluate(EvaluationInput(
                state["code"], state["params"], state["universe"], market, Decimal("100000.00"),
                ExecutionTerms(), walk_forward=True,
            ))
        except MarketError as error:
            self.strategies.abort_trial(strategy_id, trials)
            if error.code in SANDBOX_ERRORS:
                self.emit(state, "sandbox_result", BACKTEST, str(error), {"passed": False, "code": error.code})
            return {"failure": str(error), "failure_code": error.code, "retryable": error.code in SANDBOX_ERRORS}

        report = self.strategies.save_report(strategy_id, version_id, trials, result)
        status, gate = report["status"], report["gate"]
        passed = status == "VERIFIED" and gate is not None and gate["passed"] is True
        gate_applied = True
        if status == "GATE_FAILED" or passed:
            gate_applied = self.research.apply_gate_status(strategy_id, version_id, trials, status)
        self.emit(state, "backtest_completed", BACKTEST, f"Backtest report saved ({status})", {
            "strategy_id": strategy_id, "version_id": version_id, "report_id": report["report_id"],
            "status": status, "gate": gate, "trials_count": trials,
        })
        update = {"report_id": report["report_id"]}
        if not gate_applied:
            return {**update, "failure": "Strategy changed while the research run was evaluating",
                    "failure_code": "STRATEGY_CHANGED", "retryable": False}
        if passed:
            return {**update, "passed": True}
        if status == "GATE_FAILED" and gate is not None:
            reasons = "; ".join(gate["reasons"]) or "Walk-forward gate failed"
            return {**update, "failure": reasons, "failure_code": "GATE_FAILED"}
        return {**update, "failure": "The backtest evaluator did not supply a walk-forward gate decision",
                "failure_code": "GATE_UNAVAILABLE", "retryable": False}

    def reflect(self, state: ResearchState):
        self.emit(state, "node_started", REFLECTOR, "Decide whether another trial is needed")
        if state["passed"]:
            return {"outcome": "completed"}
        if not state["retryable"] or state["iteration"] >= state["max_iterations"]:
            return {"outcome": "failed"}
        feedback = self.complete(state, REFLECTOR, REFLECTOR_PROMPT, {
            "prompt": state["prompt"], "universe": state["universe"],
            "code": state.get("code"), "params": state.get("params"),
            "failure": state["failure"], "failure_code": state["failure_code"],
        }) or state["failure"]
        self.emit(state, "reflection_triggered", REFLECTOR, "Prepared revisions for the next strategy version", {
            "failure_code": state["failure_code"], "feedback": feedback,
        })
        return {"outcome": "retry", "feedback": feedback}
