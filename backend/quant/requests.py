from typing import Annotated

from pydantic import BaseModel, Field, FiniteFloat, StringConstraints, field_validator


DecimalString = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,18}(\.[0-9]{1,8})?$")]
Symbol = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=32)]


class StrategyVersionRequest(BaseModel):
    code: Annotated[str, StringConstraints(min_length=1, max_length=32768)]
    params: dict[str, bool | int | FiniteFloat | str] = Field(default_factory=dict)


class StrategyRequest(StrategyVersionRequest):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    description: str = ""
    universe: list[Symbol] = Field(min_length=1)
    benchmark_symbol: Symbol = "510300.SH"

    @field_validator("universe")
    @classmethod
    def unique_symbols(cls, symbols):
        if len(set(symbols)) != len(symbols):
            raise ValueError("Universe symbols must be unique")
        return symbols


class BacktestRequest(BaseModel):
    version_id: str
    start_date: str
    end_date: str
    initial_cash: DecimalString
    commission_rate: DecimalString = "0.0003"
    min_commission: DecimalString = "5.00"
    slippage_bps: Annotated[int, Field(strict=True, ge=0, lt=10000)] = 5
    walk_forward: bool = False


class PromoteRequest(BaseModel):
    version_id: str
    initial_cash: DecimalString
