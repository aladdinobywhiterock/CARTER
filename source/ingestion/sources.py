"""Adaptateurs de sources, lecture seule.

Chaque adaptateur lit un endpoint public et projette un allowlist de champs de
marché. Aucun adaptateur n'expose d'opération d'écriture : il n'y a pas de
méthode pour passer un ordre, signer, déposer ou retirer, et le transport refuse
déjà toute méthode HTTP d'écriture.

Les adaptateurs ne sont **pas** activés par défaut : la politique d'egress
n'autorise Polymarket que pour mémoire, et l'activation réelle exige G0 levé
(spec §11). Ce module rend donc la collecte déterministe et testable hors ligne.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from ingestion.canonical import ProjectionError, assert_no_personal, canonical_json, content_hash
from ingestion.transport import FetchResult, Transport

# ---------------------------------------------------------------------------
# Allowlists de champs : listes fermées, vérifiées par test.
# ---------------------------------------------------------------------------
GAMMA_MARKET_FIELDS = (
    "id", "question", "slug", "conditionId", "category", "endDate", "startDate",
    "active", "closed", "archived", "outcomes", "outcomePrices", "clobTokenIds",
    "negRisk", "negRiskOther", "resolutionSource", "acceptingOrders", "volume",
    "liquidity", "orderPriceMinTickSize", "orderMinSize", "spread",
)

CLOB_BOOK_FIELDS = ("market", "asset_id", "timestamp", "bids", "asks", "hash")
CLOB_LEVEL_FIELDS = ("price", "size")
CLOB_PRICE_FIELDS = ("price", "mid", "spread", "timestamp")

DATA_POSITION_FIELDS = (
    "asset", "conditionId", "size", "avgPrice", "initialValue", "currentValue",
    "cashPnl", "percentPnl", "realizedPnl", "curPrice", "redeemable", "mergeable",
    "outcome", "outcomeIndex", "oppositeAsset", "endDate", "negativeRisk",
)


class AdapterError(ValueError):
    """Réponse source inexploitable (forme inattendue, valeur hors domaine)."""


# ---------------------------------------------------------------------------
# Normalisation des valeurs
# ---------------------------------------------------------------------------
def _decimal(value: Any, *, field_name: str) -> Decimal:
    if isinstance(value, bool):
        raise AdapterError(f"{field_name} : booléen inattendu")
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise AdapterError(f"{field_name} : valeur non numérique {value!r}") from exc


def _timestamp(value: Any, *, field_name: str) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        # Le CLOB renvoie l'horodatage en millisecondes sous forme de chaîne.
        value = int(value.strip())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 1e11:  # millisecondes
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise AdapterError(f"{field_name} : horodatage hors domaine {value!r}") from exc
    text = str(value).strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise AdapterError(f"{field_name} : date invalide {value!r}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Objets normalisés
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MarketRecord:
    platform: str
    platform_market_id: str
    question: str
    status: str
    category: str | None
    opened_at: datetime | None
    scheduled_end: datetime | None
    resolution_source: str | None
    is_other_outcome: bool
    token_ids: tuple[str, ...]
    neg_risk: bool
    exhaustiveness: str          # explicit_complete | has_other | unknown
    exhaustiveness_evidence: str | None
    tick_size: Decimal | None
    min_order_size: Decimal | None
    content_hash: str
    observation_ref: str


@dataclass(frozen=True)
class BookRecord:
    platform: str
    token_id: str
    bids: tuple[tuple[float, float], ...]   # (prix, taille), triés décroissant
    asks: tuple[tuple[float, float], ...]   # (prix, taille), triés croissant
    source_ts: datetime | None
    content_hash: str
    observation_ref: str

    def as_liquidity_input(self) -> dict[str, Any]:
        """Forme attendue par `polyrisk.formulas.liquidity`."""
        return {
            "bids": [[p, s] for p, s in self.bids],
            "asks": [[p, s] for p, s in self.asks] if self.asks else None,
        }


@dataclass(frozen=True)
class PersonalPosition:
    """Position personnelle : destinée à `private.*`, jamais à `market.*`."""

    platform: str
    token_id: str
    condition_id: str
    size: Decimal
    avg_price: Decimal | None
    current_value: Decimal | None
    outcome: str | None
    redeemable: bool
    mergeable: bool
    neg_risk: bool
    content_hash: str
    observation_ref: str


# ---------------------------------------------------------------------------
# Adaptateurs
# ---------------------------------------------------------------------------
@dataclass
class GammaAdapter:
    transport: Transport

    host = "gamma-api.polymarket.com"

    def __post_init__(self) -> None:
        self.transport.platform = "polymarket_gamma"
        self.transport.api_version = "v1"

    def market(self, platform_market_id: str) -> tuple[MarketRecord, FetchResult]:
        result = self.transport.get_json(self.host, f"/markets/{platform_market_id}")
        payload = result.payload
        if isinstance(payload, list):
            if len(payload) != 1:
                raise AdapterError(f"réponse inattendue : {len(payload)} marchés")
            payload = payload[0]
        if not isinstance(payload, Mapping):
            raise AdapterError("réponse Gamma non objet")
        record = self._normalise(payload, result)
        return record, result

    def markets(self, *, limit: int = 20, offset: int = 0) -> list[MarketRecord]:
        if not 1 <= limit <= 500:
            raise AdapterError("limit hors bornes 1..500")
        if offset < 0:
            raise AdapterError("offset négatif")
        result = self.transport.get_json(
            self.host, "/markets", params={"limit": limit, "offset": offset}
        )
        payload = result.payload
        if not isinstance(payload, list):
            raise AdapterError("réponse Gamma non liste")
        return [self._normalise(item, result) for item in payload]

    def _normalise(self, raw: Mapping[str, Any], result: FetchResult) -> MarketRecord:
        assert_no_personal({k: raw.get(k) for k in GAMMA_MARKET_FIELDS})
        question = str(raw.get("question") or "").strip()
        if not question:
            raise AdapterError("marché sans question")
        market_id = raw.get("id", raw.get("conditionId"))
        if market_id in (None, ""):
            raise AdapterError("marché sans identifiant")
        neg_risk = bool(raw.get("negRisk"))
        other = bool(raw.get("negRiskOther"))
        exhaustiveness = "has_other" if other else "unknown"
        evidence = "negRiskOther=true (source)" if other else None

        token_ids = _json_list(raw.get("clobTokenIds"))
        if not token_ids:
            raise AdapterError("marché sans token CLOB")
        outcomes = _json_list(raw.get("outcomes"))
        if outcomes and len(outcomes) != len(token_ids):
            raise AdapterError("incohérence outcomes/clobTokenIds")

        status = "open"
        if raw.get("closed"):
            status = "closed"
        if raw.get("archived") and not raw.get("closed"):
            status = "voided"

        return MarketRecord(
            platform="polymarket",
            platform_market_id=str(market_id),
            question=question,
            status=status,
            category=_optional_text(raw.get("category")),
            opened_at=_timestamp(raw.get("startDate"), field_name="startDate"),
            scheduled_end=_timestamp(raw.get("endDate"), field_name="endDate"),
            resolution_source=_optional_text(raw.get("resolutionSource")),
            is_other_outcome=other,
            token_ids=token_ids,
            neg_risk=neg_risk,
            exhaustiveness=exhaustiveness,
            exhaustiveness_evidence=evidence,
            tick_size=_optional_decimal(raw.get("orderPriceMinTickSize"), "orderPriceMinTickSize"),
            min_order_size=_optional_decimal(raw.get("orderMinSize"), "orderMinSize"),
            content_hash=result.content_hash,
            observation_ref=result.request_hash,
        )


@dataclass
class ClobAdapter:
    transport: Transport

    host = "clob.polymarket.com"

    def __post_init__(self) -> None:
        self.transport.platform = "polymarket_clob"
        self.transport.api_version = "v1"

    def book(self, token_id: str) -> BookRecord:
        if not token_id or not str(token_id).strip():
            raise AdapterError("token_id vide")
        result = self.transport.get_json(
            self.host, "/book", params={"token_id": str(token_id)}
        )
        payload = result.payload
        if not isinstance(payload, Mapping):
            raise AdapterError("carnet non objet")
        assert_no_personal({k: payload.get(k) for k in CLOB_BOOK_FIELDS})
        asset = str(payload.get("asset_id") or token_id)
        bids = _levels(payload.get("bids"), descending=True)
        asks = _levels(payload.get("asks"), descending=False)
        return BookRecord(
            platform="polymarket",
            token_id=asset,
            bids=bids,
            asks=asks,
            source_ts=_timestamp(payload.get("timestamp"), field_name="timestamp"),
            content_hash=result.content_hash,
            observation_ref=result.request_hash,
        )

    def midpoint(self, token_id: str) -> tuple[Decimal, FetchResult]:
        result = self.transport.get_json(
            self.host, "/midpoint", params={"token_id": str(token_id)}
        )
        payload = result.payload
        if not isinstance(payload, Mapping) or "mid" not in payload:
            raise AdapterError("midpoint absent")
        return _decimal(payload["mid"], field_name="mid"), result

    def tick_size(self, token_id: str) -> tuple[Decimal, FetchResult]:
        result = self.transport.get_json(
            self.host, "/tick-size", params={"token_id": str(token_id)}
        )
        payload = result.payload
        if not isinstance(payload, Mapping):
            raise AdapterError("tick-size non objet")
        value = payload.get("minimum_tick_size", payload.get("tick_size"))
        return _decimal(value, field_name="tick_size"), result


@dataclass
class DataApiAdapter:
    """Positions personnelles. Aucun chemin de code ne les pousse vers market.*."""

    transport: Transport

    host = "data-api.polymarket.com"

    def __post_init__(self) -> None:
        self.transport.platform = "polymarket_data"
        self.transport.api_version = "v2"

    def positions(self, address: str, *,
                  limit: int = 100) -> list[PersonalPosition]:
        if not _looks_like_address(address):
            raise AdapterError("adresse invalide : attendu 0x + 40 hexadécimaux")
        if not 1 <= limit <= 500:
            raise AdapterError("limit hors bornes 1..500")
        # L'adresse est un paramètre de requête : jamais dans le chemin, pour
        # qu'elle ne finisse pas dans les journaux d'accès (spec §2.4).
        result = self.transport.get_json(
            self.host, "/positions", params={"user": address, "limit": limit}
        )
        payload = result.payload
        if not isinstance(payload, list):
            raise AdapterError("réponse positions non liste")
        return [self._normalise(item, result) for item in payload]

    def _normalise(self, raw: Mapping[str, Any], result: FetchResult) -> PersonalPosition:
        asset = raw.get("asset") or raw.get("token_id")
        if asset in (None, ""):
            raise AdapterError("position sans token")
        size = _decimal(raw.get("size", 0), field_name="size")
        if size < 0:
            raise AdapterError("taille négative")
        return PersonalPosition(
            platform="polymarket",
            token_id=str(asset),
            condition_id=str(raw.get("conditionId") or ""),
            size=size,
            avg_price=_optional_decimal(raw.get("avgPrice"), "avgPrice"),
            current_value=_optional_decimal(raw.get("currentValue"), "currentValue"),
            outcome=_optional_text(raw.get("outcome")),
            redeemable=bool(raw.get("redeemable")),
            mergeable=bool(raw.get("mergeable")),
            neg_risk=bool(raw.get("negativeRisk")),
            content_hash=result.content_hash,
            observation_ref=result.request_hash,
        )


@dataclass
class PolygonRpcAdapter:
    """Lecture de chaîne uniquement : `eth_call` et `eth_getLogs`."""

    transport: Transport

    host = "polygon-rpc.com"

    def __post_init__(self) -> None:
        self.transport.platform = "polygon_rpc"
        self.transport.api_version = "jsonrpc-2.0"

    def chain_id(self) -> int:
        result = self.transport.rpc(self.host, "eth_chainId")
        value = result.payload
        if not isinstance(value, str) or not value.startswith("0x"):
            raise AdapterError("eth_chainId non hexadécimal")
        return int(value, 16)

    def balance_of(self, token_contract: str, account: str,
                   *, block: str = "latest") -> int:
        """Solde ERC-20 : la chaîne est la source de référence des soldes."""
        _require_address(token_contract, "token_contract")
        _require_address(account, "account")
        selector = "0x70a08231"  # balanceOf(address)
        data = selector + account.lower().replace("0x", "").rjust(64, "0")
        result = self.transport.rpc(
            self.host, "eth_call",
            [{"to": token_contract, "data": data}, block],
        )
        value = result.payload
        if not isinstance(value, str) or not value.startswith("0x"):
            raise AdapterError("eth_call sans données hexadécimales")
        if value in ("0x", "0x0"):
            return 0
        return int(value, 16)


# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------
def _json_list(value: Any) -> tuple[str, ...]:
    """Gamma renvoie ces champs en JSON encodé dans une chaîne."""
    if value is None:
        return ()
    if isinstance(value, str):
        import json

        try:
            parsed = json.loads(value)
        except ValueError as exc:
            raise AdapterError(f"liste JSON invalide : {value!r}") from exc
    elif isinstance(value, (list, tuple)):
        parsed = list(value)
    else:
        raise AdapterError(f"type de liste inattendu : {type(value).__name__}")
    return tuple(str(item) for item in parsed)


def _levels(value: Any, *, descending: bool) -> tuple[tuple[float, float], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise AdapterError("niveaux de carnet non listes")
    levels: list[tuple[float, float]] = []
    for item in value:
        if isinstance(item, Mapping):
            price, size = item.get("price"), item.get("size")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            price, size = item
        else:
            raise AdapterError(f"niveau de carnet invalide : {item!r}")
        price_d = _decimal(price, field_name="price")
        size_d = _decimal(size, field_name="size")
        if not (0 <= price_d <= 1):
            raise AdapterError(f"prix hors [0,1] : {price_d}")
        if size_d < 0:
            raise AdapterError(f"taille négative : {size_d}")
        levels.append((float(price_d), float(size_d)))
    levels.sort(key=lambda level: level[0], reverse=descending)
    return tuple(levels)


def _optional_decimal(value: Any, field_name: str) -> Decimal | None:
    if value in (None, ""):
        return None
    return _decimal(value, field_name=field_name)


def _optional_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value).strip() or None


def _looks_like_address(value: str) -> bool:
    import re

    return bool(re.fullmatch(r"0x[0-9a-fA-F]{40}", str(value or "").strip()))


def _require_address(value: str, field_name: str) -> None:
    if not _looks_like_address(value):
        raise AdapterError(f"{field_name} invalide : 0x + 40 hexadécimaux attendu")
