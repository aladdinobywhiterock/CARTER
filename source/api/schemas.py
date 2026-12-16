"""Schémas Pydantic v2 de l'API POLYRISK v1 (lecture seule).

Toute entrée est validée strictement (champs supplémentaires refusés, nombres
finis, horodatages porteurs de fuseau). Les sorties sérialisent toujours les
statuts : ``unavailable`` n'est jamais remplacé par zéro.
"""
from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator

MarketQuality = Literal[
    "ok", "stale", "partial", "one_sided", "crossed", "empty", "unavailable", "repaired"
]
ConstraintKind = Literal["implies", "excludes", "at_most_one", "at_least_one", "exactly_one"]
ComboRule = Literal["all_or_nothing", "product", "unknown"]
Side = Literal[-1, 1]

MAX_MARKETS = 64
MAX_LEGS = 256
MAX_CONSTRAINTS = 128
MAX_COMBOS = 64


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class MarketInput(_Strict):
    market_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@-]*$")
    p_yes: float = Field(ge=0.0, le=1.0)
    observed_at: AwareDatetime
    source: str = Field(min_length=1, max_length=128)
    quality: MarketQuality = "ok"
    rules_version_id: str | None = Field(default=None, min_length=1, max_length=128)
    source_snapshot_id: str | None = Field(default=None, min_length=1, max_length=256)


class LegInput(_Strict):
    market_id: str = Field(min_length=1, max_length=128)
    side: Side
    quantity: float = Field(ge=0.0, le=1e12)
    unit_cost: float = Field(ge=0.0, le=1.0)


class ConstraintInput(_Strict):
    kind: ConstraintKind
    markets: list[str] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def _shape(self) -> "ConstraintInput":
        if self.kind in ("implies", "excludes") and len(self.markets) != 2:
            raise ValueError(f"{self.kind} exige exactement deux marchés")
        if self.kind in ("implies", "excludes") and self.markets[0] == self.markets[1]:
            raise ValueError(f"{self.kind} exige deux marchés distincts")
        if len(set(self.markets)) != len(self.markets):
            raise ValueError("marchés dupliqués dans une contrainte")
        return self


class ComboInput(_Strict):
    legs: list[tuple[str, Side]] = Field(min_length=1, max_length=16)
    quantity: float = Field(ge=0.0, le=1e12)
    unit_cost: float = Field(ge=0.0, le=1.0)


class CorrelationInput(_Strict):
    matrix: list[list[float]] = Field(min_length=1, max_length=MAX_MARKETS)
    version: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=128)


class PortfolioInput(_Strict):
    as_of: AwareDatetime
    horizon: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._:/-]*$")
    alpha: float = Field(default=0.95, gt=0.0, lt=1.0)
    combo_rule: ComboRule = "unknown"
    markets: list[MarketInput] = Field(min_length=1, max_length=MAX_MARKETS)
    legs: list[LegInput] = Field(default_factory=list, max_length=MAX_LEGS)
    constraints: list[ConstraintInput] = Field(default_factory=list, max_length=MAX_CONSTRAINTS)
    combos: list[ComboInput] = Field(default_factory=list, max_length=MAX_COMBOS)
    correlation: CorrelationInput | None = None

    @model_validator(mode="after")
    def _references(self) -> "PortfolioInput":
        ids = [m.market_id for m in self.markets]
        if len(set(ids)) != len(ids):
            raise ValueError("market_id dupliqué")
        known = set(ids)
        for leg in self.legs:
            if leg.market_id not in known:
                raise ValueError(f"jambe sur marché inconnu : {leg.market_id}")
        for c in self.constraints:
            for mid in c.markets:
                if mid not in known:
                    raise ValueError(f"contrainte sur marché inconnu : {mid}")
        for combo in self.combos:
            for mid, _side in combo.legs:
                if mid not in known:
                    raise ValueError(f"combo sur marché inconnu : {mid}")
        if self.correlation is not None:
            n = len(ids)
            m = self.correlation.matrix
            if len(m) != n or any(len(row) != n for row in m):
                raise ValueError(f"matrice de corrélation attendue en {n}×{n}")
            for i, row in enumerate(m):
                for j, value in enumerate(row):
                    if not math.isfinite(value) or value < -1.0 - 1e-9 or value > 1.0 + 1e-9:
                        raise ValueError("coefficient de corrélation hors [-1,1]")
                if abs(row[i] - 1.0) > 1e-9:
                    raise ValueError("diagonale de corrélation différente de 1")
                for j in range(i + 1, n):
                    if abs(row[j] - m[j][i]) > 1e-9:
                        raise ValueError("matrice de corrélation non symétrique")
        return self


class RiskReportRequest(_Strict):
    portfolio: PortfolioInput


ScenarioKind = Literal["correlation_stress", "extreme_stress"]


class ScenarioInput(_Strict):
    kind: ScenarioKind
    delta: float | None = Field(default=None, ge=0.0, le=1.0)
    sides: list[Side] | None = None

    @model_validator(mode="after")
    def _per_kind(self) -> "ScenarioInput":
        if self.kind == "correlation_stress":
            if self.delta is None:
                raise ValueError("correlation_stress exige delta")
            if self.sides is not None and not self.sides:
                raise ValueError("sides ne peut pas être vide")
        else:
            if self.delta is not None or self.sides is not None:
                raise ValueError("extreme_stress n'accepte ni delta ni sides")
        return self


class ScenarioRequest(_Strict):
    portfolio: PortfolioInput
    scenario: ScenarioInput


class ErrorBody(_Strict):
    code: str
    message: str
    details: list[str] | None = None


class ErrorEnvelope(_Strict):
    error: ErrorBody
    request_id: str


class Staleness(_Strict):
    status: Literal["fresh", "stale", "unknown"]
    max_age_s: float | None
    ttl_s: float
    as_of: str


class ReportResponse(_Strict):
    report_id: str
    score_id: str
    as_of: str
    horizon: str
    formula_version: str
    status: Literal["validated", "unvalidated", "unavailable", "stale", "repaired"]
    input_hash: str
    input_snapshot_ids: list[str]
    environment_id: str
    data_quality: str
    staleness: Staleness
    warnings: list[str]
    metrics: dict


class AuditResponse(_Strict):
    score_id: str
    report_id: str
    formula_version: str
    input_hash: str
    normalized_input_hash: str
    as_of: str
    horizon: str
    environment_id: str
    code_commit: str
    code_commit_registered: bool
    python_version: str
    numpy_version: str
    scipy_version: str
    data_snapshot_manifest: list[dict]
    input_snapshot_ids: list[str]
    warnings: list[str]
    tolerance_regime: str
    review_status: Literal["reviewed", "unreviewed", "not_applicable"]


class BookLevel(_Strict):
    price: float = Field(ge=0.0, le=1.0)
    size: float = Field(ge=0.0)


class BookSnapshot(_Strict):
    market_id: str = Field(min_length=1, max_length=128)
    bids: list[BookLevel] = Field(default_factory=list, max_length=500)
    asks: list[BookLevel] = Field(default_factory=list, max_length=500)
    mid: float = Field(gt=0.0, lt=1.0)
    observed_at: AwareDatetime
    source: str = Field(min_length=1, max_length=128)
    fee_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class LiquidityResponse(_Strict):
    market_id: str
    as_of: str
    observed_at: str
    source: str
    formula_version: str
    data_quality: str
    staleness: Staleness
    warnings: list[str]
    metrics: dict
