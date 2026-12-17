"""Import utilisateur — adaptateur de première classe (option B, spec §4 M1).

L'utilisateur apporte ses positions et ses prix par CSV ou par saisie ; aucune
source de plateforme n'est contactée. C'est le seul chemin de données qui reste
disponible si G0 n'est pas levé.

Le parseur est strict et ne devine rien :

- en-tête obligatoire, colonnes inconnues refusées (pas d'ingestion silencieuse) ;
- séparateur et encodage explicites, aucune conversion de locale implicite ;
- une ligne invalide fait échouer l'import avec son numéro de ligne ;
- un prix hors [0, 1] est une erreur, pas une valeur ramenée dans l'intervalle.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Iterable, Mapping, Sequence

REQUIRED_COLUMNS = ("market_id", "side", "quantity", "p_yes")
OPTIONAL_COLUMNS = ("unit_cost", "observed_at", "source", "rules_version_id")
ALLOWED_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

MAX_ROWS = 1000
MAX_LINE_LENGTH = 4096


class ImportError_(ValueError):
    """Erreur d'import, toujours rattachée à une ligne identifiable."""

    def __init__(self, message: str, *, line: int | None = None) -> None:
        self.line = line
        super().__init__(f"ligne {line} : {message}" if line else message)


@dataclass(frozen=True)
class ImportedLeg:
    market_id: str
    side: int
    quantity: float
    p_yes: float
    unit_cost: float
    observed_at: datetime
    source: str
    rules_version_id: str | None


@dataclass(frozen=True)
class ImportResult:
    legs: tuple[ImportedLeg, ...]
    as_of: datetime
    rows_accepted: int
    rows_rejected: int
    warnings: tuple[str, ...] = ()


def parse_csv(text: str, *, default_source: str = "user_import",
              delimiter: str = ",", as_of: datetime | None = None) -> ImportResult:
    """Analyse un CSV de positions et produit des jambes validées.

    Aucune écriture, aucun accès réseau : la fonction est pure et testable.
    """
    if not isinstance(text, str):
        raise ImportError_("contenu CSV attendu en texte")
    if len(text) > MAX_ROWS * MAX_LINE_LENGTH:
        raise ImportError_(f"fichier au-delà de la borne {MAX_ROWS} lignes")
    stripped = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(stripped), delimiter=delimiter)
    if reader.fieldnames is None:
        raise ImportError_("en-tête absent")
    header = [name.strip() for name in reader.fieldnames]
    unknown = sorted(set(header) - set(ALLOWED_COLUMNS))
    if unknown:
        raise ImportError_(f"colonnes inconnues refusées : {', '.join(unknown)}")
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise ImportError_(f"colonnes obligatoires absentes : {', '.join(missing)}")
    reader.fieldnames = header

    fallback = as_of or datetime.now(timezone.utc)
    legs: list[ImportedLeg] = []
    accepted = rejected = 0
    warnings: list[str] = []
    for offset, row in enumerate(reader, start=2):
        if offset > MAX_ROWS + 1:
            raise ImportError_(f"plus de {MAX_ROWS} lignes de données")
        if row is None or all((v or "").strip() == "" for v in row.values()):
            continue
        try:
            legs.append(_leg(row, fallback, default_source))
            accepted += 1
        except ImportError_ as exc:
            rejected += 1
            raise ImportError_(str(exc).replace(f"ligne {exc.line} : ", ""), line=offset) from exc
    if not legs:
        raise ImportError_("aucune position exploitable dans le fichier")
    if rejected:
        warnings.append(f"{rejected} ligne(s) rejetée(s)")
    return ImportResult(tuple(legs), fallback, accepted, rejected, tuple(warnings))


def _leg(row: Mapping[str, str], fallback: datetime, default_source: str) -> ImportedLeg:
    market_id = (row.get("market_id") or "").strip()
    if not market_id:
        raise ImportError_("market_id vide")
    if len(market_id) > 128:
        raise ImportError_("market_id trop long")
    side_text = (row.get("side") or "").strip().upper()
    side = {"YES": 1, "+1": 1, "1": 1, "NO": -1, "-1": -1}.get(side_text)
    if side is None:
        raise ImportError_(f"côté invalide {side_text!r} : YES/NO attendu")
    quantity = _decimal(row.get("quantity"), "quantity")
    if quantity < 0:
        raise ImportError_("quantité négative")
    p_yes = _decimal(row.get("p_yes"), "p_yes")
    if not (0 <= p_yes <= 1):
        raise ImportError_(f"p_yes hors [0,1] : {p_yes}")
    unit_cost_raw = (row.get("unit_cost") or "").strip()
    unit_cost = _decimal(unit_cost_raw, "unit_cost") if unit_cost_raw else (
        p_yes if side == 1 else Decimal(1) - p_yes
    )
    if not (0 <= unit_cost <= 1):
        raise ImportError_(f"unit_cost hors [0,1] : {unit_cost}")
    observed_raw = (row.get("observed_at") or "").strip()
    observed = _parse_time(observed_raw) if observed_raw else fallback
    return ImportedLeg(
        market_id=market_id,
        side=side,
        quantity=float(quantity),
        p_yes=float(p_yes),
        unit_cost=float(unit_cost),
        observed_at=observed,
        source=(row.get("source") or default_source).strip() or default_source,
        rules_version_id=(row.get("rules_version_id") or "").strip() or None,
    )


def _decimal(value: str | None, field_name: str) -> Decimal:
    text = (value or "").strip()
    if not text:
        raise ImportError_(f"{field_name} vide")
    try:
        result = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ImportError_(f"{field_name} non numérique : {text!r}") from exc
    if not result.is_finite():
        raise ImportError_(f"{field_name} non fini : {text!r}")
    return result


def _parse_time(value: str) -> datetime:
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ImportError_(f"observed_at invalide : {value!r}") from exc
    if parsed.tzinfo is None:
        raise ImportError_("observed_at doit porter un fuseau horaire")
    return parsed


def to_portfolio_markets(legs: Iterable[ImportedLeg]) -> list[dict[str, object]]:
    """Regroupe les jambes par marché pour construire `PortfolioInput.markets`.

    Une seule référence de prix par marché : si deux lignes donnent des `p_yes`
    différents pour le même marché, l'import est refusé plutôt que de choisir
    silencieusement une valeur.
    """
    seen: dict[str, ImportedLeg] = {}
    for leg in legs:
        previous = seen.get(leg.market_id)
        if previous is not None:
            if abs(previous.p_yes - leg.p_yes) > 1e-12:
                raise ImportError_(
                    f"p_yes contradictoires pour {leg.market_id} : "
                    f"{previous.p_yes} et {leg.p_yes}"
                )
            if previous.observed_at != leg.observed_at:
                raise ImportError_(
                    f"observed_at contradictoires pour {leg.market_id}"
                )
            continue
        seen[leg.market_id] = leg
    return [
        {
            "market_id": leg.market_id,
            "p_yes": leg.p_yes,
            "observed_at": leg.observed_at.isoformat(),
            "source": leg.source,
            "quality": "ok",
            **({"rules_version_id": leg.rules_version_id} if leg.rules_version_id else {}),
        }
        for leg in sorted(seen.values(), key=lambda item: item.market_id)
    ]


def to_portfolio_legs(legs: Sequence[ImportedLeg]) -> list[dict[str, object]]:
    return [
        {
            "market_id": leg.market_id,
            "side": leg.side,
            "quantity": leg.quantity,
            "unit_cost": leg.unit_cost,
        }
        for leg in legs
    ]
