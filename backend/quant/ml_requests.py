from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from .requests import DecimalString, Symbol


class RidgeHyperparams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alpha: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)] = 1.0


class LightGBMHyperparams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n_estimators: Annotated[int, Field(strict=True, ge=10, le=300)] = 60
    learning_rate: Annotated[float, Field(strict=True, gt=0, le=0.5)] = 0.05
    max_depth: Annotated[int, Field(strict=True, ge=2, le=8)] = 3
    num_leaves: Annotated[int, Field(strict=True, ge=3, le=63)] = 7
    min_child_samples: Annotated[int, Field(strict=True, ge=5, le=100)] = 10


class MLEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MLPromoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    initial_cash: DecimalString

    @field_validator("initial_cash")
    @classmethod
    def positive_cash(cls, value):
        if Decimal(value) <= 0:
            raise ValueError("initial_cash must be positive")
        return value


class MLConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    horizon_days: Annotated[int, Field(strict=True, ge=1, le=20)] = 5
    retrain_every_days: Annotated[int, Field(strict=True, ge=5, le=60)] = 20
    window_mode: Literal["expanding", "rolling"] = "expanding"
    train_window_days: Annotated[int, Field(strict=True, ge=40, le=500)] = 120
    top_k: Annotated[int, Field(strict=True, ge=1)] = 2
    max_weight: Annotated[Decimal, Field(gt=0, le=1, allow_inf_nan=False)] = Decimal("0.40")
    min_score: Annotated[Decimal, Field(allow_inf_nan=False)] = Decimal("0.0")
    initial_cash: DecimalString = "100000.00"
    commission_rate: DecimalString = "0.0003"
    min_commission: DecimalString = "5.00"
    slippage_bps: Annotated[int, Field(strict=True, ge=0, le=9999)] = 5
    hyperparams: dict = Field(default_factory=dict)


class MLCreateRequest(MLConfig):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    model_type: Literal["ridge", "lightgbm"]
    universe: list[Symbol] = Field(min_length=3)
    benchmark_symbol: Symbol = "510300.SH"
    start_date: str
    end_date: str

    @field_validator("universe")
    @classmethod
    def unique_symbols(cls, symbols):
        if len(set(symbols)) != len(symbols):
            raise ValueError("Universe symbols must be unique")
        return symbols

    @model_validator(mode="after")
    def validate_config(self):
        if self.top_k > len(self.universe):
            raise ValueError("top_k must be at most the size of the universe")
        if Decimal(self.initial_cash) <= 0 or Decimal(self.commission_rate) > 1:
            raise ValueError("initial_cash must be positive and commission_rate at most one")
        params_type = RidgeHyperparams if self.model_type == "ridge" else LightGBMHyperparams
        self.hyperparams = params_type.model_validate(self.hyperparams).model_dump()
        return self
