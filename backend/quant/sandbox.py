from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from decimal import Decimal
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import ContextManager, Protocol

from ..market.models import MarketError


class SignalSession(Protocol):
    def weights(
        self, history: Sequence[dict], positions: Mapping[str, int], params: Mapping,
    ) -> dict[str, Decimal]: ...


class SandboxRunner(Protocol):
    def open(self, code: str, universe: Sequence[str]) -> ContextManager[SignalSession]: ...


class SubprocessSandbox:
    def __init__(self, timeout: float = 5):
        self.timeout = timeout

    @contextmanager
    def open(self, code: str, universe: Sequence[str]) -> Iterator[SignalSession]:
        worker = Path(__file__).with_name("sandbox_worker.py").resolve()
        env = {
            name: os.environ[name] for name in ("SystemRoot", "WINDIR") if name in os.environ
        }
        env.update(OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_NUM_THREADS="1")
        with TemporaryDirectory(prefix="quant-signal-") as directory:
            with subprocess.Popen(
                [sys.executable, "-IBu", str(worker)], cwd=directory, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8",
            ) as process, ThreadPoolExecutor(max_workers=1) as io:
                session = _SubprocessSession(process, io, self.timeout, set(universe))
                try:
                    session.request({"code": code})
                    yield session
                finally:
                    if process.poll() is None:
                        process.kill()


class _SubprocessSession:
    def __init__(self, process, io, timeout, universe):
        self.process = process
        self.io = io
        self.timeout = timeout
        self.universe = universe

    def _exchange(self, payload):
        self.process.stdin.write(json.dumps(payload, allow_nan=False) + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())

    def request(self, payload):
        try:
            result = self.io.submit(self._exchange, payload).result(timeout=self.timeout)
        except TimeoutError as exc:
            self.process.kill()
            raise MarketError(408, "SANDBOX_TIMEOUT", "Signal sandbox exceeded its time limit") from exc
        except (OSError, ValueError) as exc:
            raise MarketError(400, "SANDBOX_VIOLATION", "Signal sandbox terminated without a result") from exc
        if "error" in result:
            raise MarketError(400, "SANDBOX_VIOLATION", result["error"])
        return result

    def weights(self, history, positions, params):
        result = self.request({"history": history, "positions": positions, "params": params})
        weights = {symbol: Decimal(value) for symbol, value in result["weights"].items()}
        if (not weights.keys() <= self.universe
                or any(not weight.is_finite() or not 0 <= weight <= 1 for weight in weights.values())
                or sum(map(Fraction, weights.values())) > 1):
            raise MarketError(400, "SANDBOX_VIOLATION", "Weights must be finite, non-negative and sum to at most one within the universe")
        return weights
