"""API POLYRISK v1 — lecture seule.

Toutes les routes délèguent le calcul au noyau pur ``polyrisk.formulas``. Aucune
route d'ordre, de signature, de dépôt/retrait ou d'écriture on-chain n'existe.
Le magasin de rapports est en mémoire par défaut. Un magasin persistant peut
être fourni par injection (``report_store=``) ou configuré par
``POLYRISK_REPORT_STORE_DSN`` ; l'API n'importe pas de pilote SQL, la
persistance vit dans ``adapters.report_store``. Le stockage est limité aux
rapports, à leur provenance et à leurs références d'entrée — jamais aux ordres.

Les sources de marché (règles, ambiguïté, carnet) sont branchées par *injection*
(``app.state.market_rules_provider``, ``app.state.market_ambiguity_provider``,
``app.state.book_provider``). Sans source autorisée configurée, la réponse est
``unavailable`` avec un motif explicite — jamais une valeur inventée.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import secrets
import time
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Callable

import numpy as np
import scipy

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from api.auth import AuthError, Principal, verify_token
from api.schemas import (
    AuditResponse,
    BookSnapshot,
    LiquidityResponse,
    ReportResponse,
    RiskReportRequest,
    ScenarioRequest,
    Staleness,
)
from polyrisk.formulas import (
    extreme_stress_table,
    n_eff_signal,
    n_equiv,
    pnl_by_state,
    stress_correlation,
    var_es,
)
from polyrisk.formulas.blocks import portfolio_es_bounds
from polyrisk.formulas.liquidity import (
    PARTIAL_FLAG,
    VERY_ILLIQUID_FLAG,
    book_status,
    depth_at_slippage,
    liquidation_value,
)

FORMULA_VERSION = "0.6.5"
MAX_AGE_S = 300.0
QUOTA_LIMIT = 60
QUOTA_WINDOW_S = 60.0
MAX_STRESS_MARKETS = 20

# Starlette 1.9 déprécie HTTP_422_UNPROCESSABLE_ENTITY au profit du nom RFC 9110.
UNPROCESSABLE = int(getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422))


# ---------------------------------------------------------------------------
# Erreurs et quota
# ---------------------------------------------------------------------------
def _body(code: str, message: str, details: list[str] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details}


class ReportStore:
    """Magasin mémoire dédupliqué par (locataire, sujet, input_hash)."""

    def __init__(self) -> None:
        self._by_id: dict[str, "_StoredReport"] = {}
        self._by_key: dict[tuple[str, str, str], str] = {}
        self._lock = threading.RLock()

    def put(self, principal: Principal, report: ReportResponse, audit: AuditResponse) -> "_StoredReport":
        key = (principal.tenant, principal.subject, report.input_hash)
        with self._lock:
            existing = self._by_key.get(key)
            if existing is not None:
                return self._by_id[existing]
            stored = _StoredReport(principal.tenant, principal.subject, report, audit)
            self._by_id[report.report_id] = stored
            self._by_key[key] = report.report_id
            return stored

    def get(self, report_id: str, principal: Principal) -> "_StoredReport":
        with self._lock:
            stored = self._by_id.get(report_id)
            if stored is None or (stored.tenant, stored.subject) != (principal.tenant, principal.subject):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=_body("report_not_found", "rapport introuvable"),
                )
            return stored

    def by_score_id(self, score_id: str, principal: Principal) -> "_StoredReport":
        with self._lock:
            for stored in self._by_id.values():
                if (stored.tenant, stored.subject) != (principal.tenant, principal.subject):
                    continue
                if stored.audit.score_id == score_id:
                    return stored
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=_body("score_not_found", "score introuvable"),
        )


@dataclass(frozen=True)
class _StoredReport:
    tenant: str
    subject: str
    report: ReportResponse
    audit: AuditResponse


class Quota:
    """Fenêtre fixe : borne le coût de calcul par (locataire, sujet, route)."""

    def __init__(self, limit: int = QUOTA_LIMIT, window_s: float = QUOTA_WINDOW_S) -> None:
        self._limit, self._window = limit, window_s
        self._hits: dict[tuple[str, str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    def consume(self, principal: Principal, route: str) -> None:
        with self._lock:
            now = time.monotonic()
            key = (principal.tenant, principal.subject, route)
            start, count = self._hits.get(key, (now, 0))
            if now - start >= self._window:
                start, count = now, 0
            if count >= self._limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=_body("quota_exceeded", "quota de requêtes dépassé"),
                    headers={"Retry-After": str(int(self._window))},
                )
            self._hits[key] = (start, count + 1)


# ---------------------------------------------------------------------------
# Qualité, fraîcheur, hash
# ---------------------------------------------------------------------------
_QUALITY_RANK = {
    "ok": 0, "repaired": 1, "partial": 2, "one_sided": 3,
    "stale": 4, "crossed": 5, "empty": 6, "unavailable": 7,
}


def _worst_quality(qualities: list[str]) -> str:
    return max(qualities, key=lambda q: _QUALITY_RANK.get(q, 7)) if qualities else "unavailable"


def _report_status(quality: str) -> str:
    if quality in ("empty", "unavailable"):
        return "unavailable"
    if quality in ("stale", "partial", "one_sided", "crossed"):
        return "stale"
    if quality == "repaired":
        return "repaired"
    return "validated"


def _input_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _staleness(as_of, observed: list) -> Staleness:
    if not observed:
        return Staleness(status="unknown", max_age_s=None, ttl_s=0, as_of=as_of.isoformat())
    newest = max(observed)
    if newest > as_of:
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail=_body("data_inconsistency", "observation postérieure à as_of"),
        )
    age = (as_of - newest).total_seconds()
    return Staleness(
        status="fresh" if age <= MAX_AGE_S else "stale",
        max_age_s=MAX_AGE_S, ttl_s=0, as_of=as_of.isoformat(),
    )


# ---------------------------------------------------------------------------
# Traduction des schémas vers les entrées du noyau
# ---------------------------------------------------------------------------
def _kernel_inputs(portfolio):
    """Convertit un PortfolioInput validé en entrées du noyau pur."""
    index = {m.market_id: i for i, m in enumerate(portfolio.markets)}
    p_yes = np.asarray([m.p_yes for m in portfolio.markets], dtype=float)
    legs = [
        (index[leg.market_id], int(leg.side), float(leg.quantity), float(leg.unit_cost))
        for leg in portfolio.legs
    ]
    constraints: list[tuple] = []
    for item in portfolio.constraints:
        idx = [index[mid] for mid in item.markets]
        if item.kind in ("implies", "excludes"):
            constraints.append((item.kind, idx[0], idx[1]))
        else:
            constraints.append((item.kind, idx))
    combos = [
        ([(index[mid], int(side)) for mid, side in combo.legs], float(combo.quantity),
         float(combo.unit_cost))
        for combo in portfolio.combos
    ]
    return index, p_yes, legs, constraints, combos


def _correlation(portfolio) -> np.ndarray | None:
    if portfolio.correlation is None:
        return None
    return np.asarray(portfolio.correlation.matrix, dtype=float)


# ---------------------------------------------------------------------------
# Calculs
# ---------------------------------------------------------------------------
def _risk_metrics(portfolio) -> dict[str, Any]:
    index, p_yes, legs, constraints, combos = _kernel_inputs(portfolio)
    warnings: list[str] = []

    bounds = portfolio_es_bounds(
        p_yes, legs, constraints=tuple(constraints), combos=tuple(combos),
        combo_rule=portfolio.combo_rule, alpha=portfolio.alpha,
    )
    metrics: dict[str, Any] = {
        "es_max": bounds.es_max,
        "es_max_status": bounds.es_max_status,
        "es_min": bounds.es_min,
        "es_min_status": bounds.es_min_status,
        "es_floor": bounds.es_floor,
        "blocks": [
            {
                "markets": [portfolio.markets[i].market_id for i in block.markets],
                "n_states": block.n_states,
                "es_min": block.es_min,
                "es_max": block.es_max,
                "es_min_status": block.es_min_status,
                "es_max_status": block.es_max_status,
                "el_min": block.el_min,
                "el_max": block.el_max,
            }
            for block in bounds.blocks
        ],
        "elapsed_ms": bounds.elapsed_ms,
    }
    if bounds.es_min_status == "non_additive_across_blocks":
        warnings.append(
            "ES_min non additive entre blocs logiques : seul le maximum par bloc est publié"
        )
    if bounds.es_max_status == "unavailable":
        warnings.append("borne ES_max indisponible : bloc trop grand ou solveur en échec")

    correlation = _correlation(portfolio)
    if correlation is None:
        warnings.append("corrélation absente : N_eq et N_eff_signal non calculés")
    elif legs:
        qty = np.asarray([leg[2] for leg in legs], dtype=float)
        side = np.asarray([leg[1] for leg in legs], dtype=int)
        market_index = np.asarray([leg[0] for leg in legs], dtype=int)
        if len(set(market_index.tolist())) != len(market_index):
            warnings.append("N_eq non calculé : plusieurs jambes sur un même marché")
        else:
            value, status = n_equiv(qty, side, p_yes[market_index], correlation)
            metrics["n_equiv"] = value
            metrics["n_equiv_status"] = status
        weights = np.ones(len(p_yes), dtype=float) / len(p_yes)
        eff, eff_status = n_eff_signal(weights, correlation)
        metrics["n_eff_signal"] = eff
        metrics["n_eff_signal_status"] = eff_status
    return metrics


def _report_for(request: Request, principal: Principal, portfolio) -> ReportResponse:
    as_of = portfolio.as_of
    stale = _staleness(as_of, [m.observed_at for m in portfolio.markets])
    quality = _worst_quality([m.quality for m in portfolio.markets])
    # Une donnée périmée ne peut pas produire un statut « validated » : la
    # fraîcheur est une dimension de qualité, pas une métadonnée décorative.
    report_status = _report_status("stale" if stale.status == "stale" else quality)

    metrics: dict[str, Any] = {}
    warnings: list[str] = []
    if report_status == "unavailable":
        warnings.append("qualité de données insuffisante : aucun calcul publié")
    else:
        metrics = _risk_metrics(portfolio)
        warnings.extend(w for w in metrics.pop("_warnings", []) if w)

    payload = portfolio.model_dump(mode="json")
    digest = _input_hash(payload)
    report_id = "rr_" + hashlib.sha256(f"{principal.tenant}\0{principal.subject}\0{digest}".encode()).hexdigest()[:32]
    score_id = hashlib.sha256(f"{digest}\0{FORMULA_VERSION}".encode()).hexdigest()[:32]

    environment_id = getattr(request.app.state, "environment_id", "unknown")
    report = ReportResponse(
        report_id=report_id,
        score_id=score_id,
        as_of=as_of.isoformat(),
        horizon=portfolio.horizon,
        formula_version=FORMULA_VERSION,
        status=report_status,
        input_hash=digest,
        input_snapshot_ids=[
            m.source_snapshot_id for m in portfolio.markets if m.source_snapshot_id
        ],
        environment_id=environment_id,
        data_quality=quality,
        staleness=stale,
        warnings=warnings,
        metrics=metrics,
    )
    commit = getattr(request.app.state, "code_commit", "") or ""
    audit = AuditResponse(
        score_id=score_id,
        report_id=report_id,
        formula_version=FORMULA_VERSION,
        input_hash=digest,
        normalized_input_hash=digest,
        as_of=as_of.isoformat(),
        horizon=portfolio.horizon,
        environment_id=environment_id,
        code_commit=commit,
        code_commit_registered=bool(commit),
        python_version=platform.python_version(),
        numpy_version=np.__version__,
        scipy_version=scipy.__version__,
        data_snapshot_manifest=[
            {
                "market_id": m.market_id,
                "source": m.source,
                "observed_at": m.observed_at.isoformat(),
                "snapshot_id": m.source_snapshot_id,
                "quality": m.quality,
            }
            for m in portfolio.markets
        ],
        input_snapshot_ids=report.input_snapshot_ids,
        warnings=warnings,
        tolerance_regime="documented_numeric_tolerance",
        review_status="unreviewed",
    )
    stored = request.app.state.reports.put(principal, report, audit)
    # Un magasin persistant attribue l'identité définitive (UUID PostgreSQL) et
    # un environnement résolu : la réponse reflète ce qui est réellement publié.
    return getattr(stored, "report", report)


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
_SECURITY = HTTPBearer(auto_error=False)


def _principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_SECURITY)],
) -> Principal:
    keyring = getattr(request.app.state, "kms_keyring", None)
    secret = getattr(request.app.state, "secret", None)
    if keyring is None and not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_body("server_misconfigured", "secret API non configuré (KMS/secret manager requis)"),
        )
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_body("unauthenticated", "en-tête Authorization manquant"),
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        if keyring is not None:
            return keyring.verify_token(credentials.credentials)
        return verify_token(secret, credentials.credentials)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_body(exc.code, exc.message),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


Auth = Annotated[Principal, Depends(_principal)]


def _default_store():
    """Magasin en mémoire, ou persistant si ``POLYRISK_REPORT_STORE_DSN`` est défini."""
    dsn = os.environ.get("POLYRISK_REPORT_STORE_DSN")
    production = os.environ.get("POLYRISK_ENV") == "production"
    if dsn:
        from adapters.report_store import store_from_env  # import différé

        store = store_from_env()
        if store is None:  # DSN présent mais inexploitable : jamais de repli silencieux
            raise RuntimeError(
                "POLYRISK_REPORT_STORE_DSN est défini mais le magasin PostgreSQL "
                "n'a pas pu être construit"
            )
        return store
    if production:
        # ADR-0001 §6.10 : en production, l'absence de configuration PostgreSQL
        # est un refus de démarrage, jamais un repli mémoire silencieux.
        raise RuntimeError(
            "POLYRISK_REPORT_STORE_DSN est obligatoire en production "
            "(aucun repli sur le magasin en mémoire)"
        )
    return ReportStore()


def create_app(*, secret: str | None = None, report_store: Any = None, kms_keyring: Any = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        close = getattr(app.state.reports, "close", None)
        if callable(close):
            close()

    app = FastAPI(
        title="POLYRISK API v1 (lecture seule)",
        version=FORMULA_VERSION,
        description=(
            "Calcul de risque déterministe délégué à polyrisk.formulas. "
            "Aucune route d'ordre, de signature ou d'écriture on-chain."
        ),
        lifespan=lifespan,
    )
    # Sans argument explicite, le secret vient de l'environnement (KMS en
    # production). Aucune valeur par défaut n'est inventée : sans secret, toutes
    # les routes authentifiées échouent en 500 `server_misconfigured`.
    app.state.secret = secret or os.environ.get("POLYRISK_SECRET") or None
    app.state.kms_keyring = kms_keyring
    key_ring_json = os.environ.get("POLYRISK_KMS_KEY_RING")
    active_kid = os.environ.get("POLYRISK_KMS_ACTIVE_KID")
    if app.state.kms_keyring is None and key_ring_json and active_kid:
        try:
            import boto3
            from api.kms_auth import KMSJWTKeyRing
            key_map = json.loads(key_ring_json)
            if not isinstance(key_map, dict):
                raise ValueError("POLYRISK_KMS_KEY_RING doit être un objet JSON")
            app.state.kms_keyring = KMSJWTKeyRing(
                client=boto3.client("kms"), keys=key_map, active_kid=active_kid
            )
        except Exception as exc:
            raise RuntimeError("initialisation du trousseau AWS KMS impossible") from exc
    if os.environ.get("POLYRISK_ENV") == "production" and app.state.kms_keyring is None:
        raise RuntimeError("POLYRISK_KMS_KEY_RING et POLYRISK_KMS_ACTIVE_KID sont obligatoires en production")
    app.state.reports = report_store if report_store is not None else _default_store()
    app.state.quota = Quota()
    app.state.environment_id = os.environ.get("POLYRISK_ENVIRONMENT_ID", "local-dev")
    app.state.code_commit = os.environ.get("POLYRISK_CODE_COMMIT", "")
    app.state.market_rules_provider = None
    app.state.market_ambiguity_provider = None
    app.state.book_provider = None

    @app.middleware("http")
    async def _request_id(request: Request, call_next: Callable):
        request.state.request_id = request.headers.get("x-request-id") or secrets.token_hex(8)
        response = await call_next(request)
        response.headers["x-request-id"] = request.state.request_id
        return response

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else _body("http_error", str(exc.detail))
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": detail, "request_id": getattr(request.state, "request_id", "")},
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg', '')}"
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=UNPROCESSABLE,
            content={
                "error": _body("validation_error", "entrée invalide", details),
                "request_id": getattr(request.state, "request_id", ""),
            },
        )

    # -- rapports ----------------------------------------------------------
    @app.post("/v1/risk-reports", response_model=ReportResponse,
              status_code=status.HTTP_201_CREATED)
    def create_risk_report(request: Request, payload: RiskReportRequest, principal: Auth) -> ReportResponse:
        request.app.state.quota.consume(principal, "risk-reports")
        return _report_for(request, principal, payload.portfolio)

    @app.get("/v1/risk-reports/{report_id}", response_model=ReportResponse)
    def get_risk_report(request: Request, report_id: str, principal: Auth) -> ReportResponse:
        return request.app.state.reports.get(report_id, principal).report

    @app.get("/v1/audit/{score_id}", response_model=AuditResponse)
    def get_audit(request: Request, score_id: str, principal: Auth) -> AuditResponse:
        return request.app.state.reports.by_score_id(score_id, principal).audit

    # -- scénarios ---------------------------------------------------------
    @app.post("/v1/scenarios")
    def create_scenario(request: Request, payload: ScenarioRequest, principal: Auth) -> dict[str, Any]:
        request.app.state.quota.consume(principal, "scenarios")
        portfolio, scenario = payload.portfolio, payload.scenario
        index, p_yes, legs, constraints, combos = _kernel_inputs(portfolio)
        quality = _worst_quality([m.quality for m in portfolio.markets])
        stale = _staleness(portfolio.as_of, [m.observed_at for m in portfolio.markets])
        scenario_status = _report_status("stale" if stale.status == "stale" else quality)
        base = {
            "as_of": portfolio.as_of.isoformat(),
            "horizon": portfolio.horizon,
            "formula_version": FORMULA_VERSION,
            "score_id": _input_hash({"portfolio": portfolio.model_dump(mode="json"),
                                     "scenario": scenario.model_dump(mode="json"),
                                     "v": FORMULA_VERSION}),
            "data_quality": quality,
            "staleness": stale.model_dump(mode="json"),
            "warnings": [],
        }
        if scenario_status == "unavailable":
            return {**base, "status": "unavailable", "metrics": {},
                    "warnings": ["qualité de données insuffisante : scénario non calculé"]}

        if scenario.kind == "correlation_stress":
            correlation = _correlation(portfolio)
            if correlation is None:
                return {**base, "status": "unavailable", "metrics": {},
                        "warnings": ["corrélation absente : stress de corrélation impossible"]}
            sides = scenario.sides or [int(leg[1]) for leg in legs]
            if len(sides) != len(p_yes):
                raise HTTPException(
                    status_code=UNPROCESSABLE,
                    detail=_body("validation_error",
                                 f"side attendu par marché ({len(p_yes)}), reçu {len(sides)}"),
                )
            stressed = stress_correlation(correlation, sides, float(scenario.delta))
            weights = np.ones(len(p_yes)) / len(p_yes)
            before, before_status = n_eff_signal(weights, correlation)
            after, after_status = n_eff_signal(weights, stressed)
            metrics = {
                "delta": float(scenario.delta),
                "correlation_stressed": stressed.round(12).tolist(),
                "n_eff_signal_before": before,
                "n_eff_signal_before_status": before_status,
                "n_eff_signal_after": after,
                "n_eff_signal_after_status": after_status,
            }
            return {**base, "status": scenario_status, "metrics": metrics}

        if len(p_yes) > MAX_STRESS_MARKETS:
            return {**base, "status": "unavailable", "metrics": {},
                    "warnings": [f"stress extrême limité à {MAX_STRESS_MARKETS} marchés"]}
        sides = [int(leg[1]) for leg in legs]
        if not sides or len(sides) != len(p_yes):
            sides = [1] * len(p_yes)
        states, probs = extreme_stress_table(p_yes, sides)
        loss = -pnl_by_state(states, legs, combos, combo_rule=portfolio.combo_rule)
        value_at_risk, expected_shortfall = var_es(loss, probs, portfolio.alpha)
        return {
            **base,
            "status": scenario_status,
            "metrics": {
                "alpha": portfolio.alpha,
                "n_states": int(len(probs)),
                "var": value_at_risk,
                "es": expected_shortfall,
                "model": "single_factor_extreme_dependence",
                "states": states.tolist(),
                "state_probabilities": probs.tolist(),
            },
        }

    # -- marchés -----------------------------------------------------------
    @app.get("/v1/markets/{market_id}/rules")
    def get_market_rules(request: Request, market_id: str, principal: Auth) -> dict[str, Any]:
        provider = request.app.state.market_rules_provider
        base = {"market_id": market_id, "formula_version": FORMULA_VERSION,
                "as_of": "", "score_id": "", "data_quality": "unavailable",
                "staleness": {"status": "unknown", "max_age_s": None, "ttl_s": 0, "as_of": ""}}
        if provider is None:
            return {**base, "status": "unavailable", "rules_version_id": None,
                    "effective_rules_hash": None,
                    "warnings": ["aucune source de règles autorisée configurée (licence requise)"]}
        payload = provider(market_id)
        if payload is None:
            return {**base, "status": "unavailable", "rules_version_id": None,
                    "effective_rules_hash": None, "warnings": ["marché ou règles introuvables"]}
        return {**base, **payload, "status": payload.get("status", "ok")}

    @app.get("/v1/markets/{market_id}/ambiguity")
    def get_market_ambiguity(request: Request, market_id: str, principal: Auth) -> dict[str, Any]:
        provider = request.app.state.market_ambiguity_provider
        base = {"market_id": market_id, "formula_version": FORMULA_VERSION,
                "as_of": "", "score_id": "", "data_quality": "unavailable",
                "staleness": {"status": "unknown", "max_age_s": None, "ttl_s": 0, "as_of": ""}}
        if provider is None:
            return {**base, "status": "unavailable", "signals": [],
                    "warnings": ["aucune source d'ambiguïté autorisée configurée (licence requise)"]}
        payload = provider(market_id)
        if payload is None:
            return {**base, "status": "unavailable", "signals": [],
                    "warnings": ["marché introuvable ou ambiguïté non évaluée"]}
        return {**base, **payload, "status": payload.get("status", "ok")}

    @app.get("/v1/markets/{market_id}/liquidity", response_model=LiquidityResponse)
    def get_market_liquidity(
        request: Request, market_id: str, principal: Auth,
        size: float = Query(default=100.0, gt=0.0, le=1e12),
        max_slippage: float = Query(default=0.05, ge=0.0, le=1.0),
    ) -> LiquidityResponse:
        provider = request.app.state.book_provider
        stale_unknown = Staleness(status="unknown", max_age_s=None, ttl_s=0, as_of="")
        if provider is None:
            return LiquidityResponse(
                market_id=market_id, as_of="", observed_at="", source="",
                formula_version=FORMULA_VERSION, data_quality="unavailable",
                staleness=stale_unknown,
                warnings=["aucune source de carnet autorisée configurée (licence requise)"],
                metrics={},
            )
        book: BookSnapshot | None = provider(market_id)
        if book is None:
            return LiquidityResponse(
                market_id=market_id, as_of="", observed_at="", source="",
                formula_version=FORMULA_VERSION, data_quality="unavailable",
                staleness=stale_unknown, warnings=["carnet introuvable"], metrics={},
            )
        bids = [(level.price, level.size) for level in book.bids]
        asks = [(level.price, level.size) for level in book.asks]
        age_s = None
        if book.observed_at is not None:
            age_s = max(0.0, (time.time() - book.observed_at.timestamp()))
        state = book_status(bids, asks, age_s=age_s, max_age_s=MAX_AGE_S)
        observed = book.observed_at.isoformat() if book.observed_at else ""
        if state != "ok":
            return LiquidityResponse(
                market_id=market_id, as_of=observed, observed_at=observed, source=book.source,
                formula_version=FORMULA_VERSION, data_quality=state,
                staleness=Staleness(status="unknown", max_age_s=MAX_AGE_S, ttl_s=0, as_of=observed),
                warnings=[f"carnet inutilisable : {state}"], metrics={},
            )
        exit_value = liquidation_value(
            bids, size, mid=book.mid, fee_rate=book.fee_rate,
            max_slippage=max_slippage, asks=asks, age_s=age_s, max_age_s=MAX_AGE_S,
        )
        depth = depth_at_slippage(bids, book.mid, max_slippage)
        warnings = []
        if PARTIAL_FLAG in exit_value.flags:
            warnings.append("exécution partielle au slippage maximal accepté")
        if VERY_ILLIQUID_FLAG in exit_value.flags:
            warnings.append("marché très illiquide : moins de 10 % exécutable")
        metrics = {
            "requested_size": size,
            "max_slippage": max_slippage,
            "status": exit_value.status,
            "reason": exit_value.reason,
            "executable_quantity": exit_value.executable_quantity,
            "executable_fraction": exit_value.executable_fraction,
            "vwap_sell": exit_value.vwap_sell,
            "gross_proceeds": exit_value.gross_proceeds,
            "fees": exit_value.fees,
            "net_proceeds": exit_value.net_proceeds,
            "slippage": exit_value.slippage,
            "flags": list(exit_value.flags),
            "depth_at_slippage": depth,
        }
        return LiquidityResponse(
            market_id=market_id, as_of=observed, observed_at=observed, source=book.source,
            formula_version=FORMULA_VERSION, data_quality=state,
            staleness=Staleness(status="fresh" if age_s is not None and age_s <= MAX_AGE_S else "stale",
                                max_age_s=MAX_AGE_S, ttl_s=0, as_of=observed),
            warnings=warnings, metrics=metrics,
        )

    return app


app = create_app()
