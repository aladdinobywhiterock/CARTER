"""Tests de l'import utilisateur (option B) : strict, sans source réseau."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ingestion.importer import (
    ImportError_,
    ImportedLeg,
    parse_csv,
    to_portfolio_legs,
    to_portfolio_markets,
)

HEADER = "market_id,side,quantity,p_yes\n"


def test_parse_minimal_csv() -> None:
    result = parse_csv(HEADER + "MKT_A,YES,10,0.4\nMKT_B,NO,5,0.7\n")
    assert result.rows_accepted == 2
    assert result.rows_rejected == 0
    first = result.legs[0]
    assert first.market_id == "MKT_A"
    assert first.side == 1
    assert first.quantity == pytest.approx(10.0)
    assert first.p_yes == pytest.approx(0.4)
    assert first.unit_cost == pytest.approx(0.4)


def test_no_leg_cost_is_complement() -> None:
    result = parse_csv(HEADER + "MKT_B,NO,5,0.7\n")
    assert result.legs[0].side == -1
    assert result.legs[0].unit_cost == pytest.approx(0.3)


@pytest.mark.parametrize("side,expected", [("yes", 1), ("YES", 1), ("+1", 1), ("1", 1),
                                          ("no", -1), ("NO", -1), ("-1", -1)])
def test_side_parsing(side: str, expected: int) -> None:
    result = parse_csv(HEADER + f"MKT_A,{side},1,0.5\n")
    assert result.legs[0].side == expected


def test_unknown_column_refused() -> None:
    with pytest.raises(ImportError_, match="colonnes inconnues"):
        parse_csv("market_id,side,quantity,p_yes,wallet\nMKT_A,YES,1,0.5\n")


def test_missing_column_refused() -> None:
    with pytest.raises(ImportError_, match="colonnes obligatoires absentes"):
        parse_csv("market_id,side,quantity\nMKT_A,YES,1\n")


def test_empty_file_refused() -> None:
    with pytest.raises(ImportError_, match="en-tête absent"):
        parse_csv("")
    with pytest.raises(ImportError_, match="aucune position exploitable"):
        parse_csv(HEADER)


def test_invalid_row_reports_line_number() -> None:
    with pytest.raises(ImportError_) as excinfo:
        parse_csv(HEADER + "MKT_A,YES,10,0.4\nMKT_B,MAYBE,1,0.5\n")
    assert "ligne 3" in str(excinfo.value)


def test_price_out_of_range_refused() -> None:
    with pytest.raises(ImportError_, match="p_yes hors"):
        parse_csv(HEADER + "MKT_A,YES,1,1.5\n")


def test_negative_quantity_refused() -> None:
    with pytest.raises(ImportError_, match="quantité négative"):
        parse_csv(HEADER + "MKT_A,YES,-1,0.5\n")


def test_non_finite_number_refused() -> None:
    with pytest.raises(ImportError_, match="non fini"):
        parse_csv(HEADER + "MKT_A,YES,nan,0.5\n")


def test_optional_columns_accepted() -> None:
    csv_text = ("market_id,side,quantity,p_yes,unit_cost,observed_at,source,rules_version_id\n"
                "MKT_A,YES,10,0.4,0.39,2026-12-15T10:00:00Z,user_import,RV1\n")
    leg = parse_csv(csv_text).legs[0]
    assert leg.unit_cost == pytest.approx(0.39)
    assert leg.observed_at == datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    assert leg.source == "user_import"
    assert leg.rules_version_id == "RV1"


def test_observed_at_without_timezone_refused() -> None:
    csv_text = HEADER.replace("p_yes", "p_yes,observed_at") + "MKT_A,YES,1,0.5,2026-12-15T10:00:00\n"
    with pytest.raises(ImportError_, match="fuseau horaire"):
        parse_csv(csv_text)


def test_default_observed_at_is_as_of() -> None:
    as_of = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    result = parse_csv(HEADER + "MKT_A,YES,1,0.5\n", as_of=as_of)
    assert result.legs[0].observed_at == as_of
    assert result.as_of == as_of


def test_blank_lines_skipped() -> None:
    result = parse_csv(HEADER + "MKT_A,YES,1,0.5\n\n\nMKT_B,NO,1,0.5\n")
    assert result.rows_accepted == 2


def test_semicolon_delimiter_supported() -> None:
    text = "market_id;side;quantity;p_yes\nMKT_A;YES;1;0.5\n"
    assert parse_csv(text, delimiter=";").rows_accepted == 1


def test_bom_stripped() -> None:
    assert parse_csv("\ufeff" + HEADER + "MKT_A,YES,1,0.5\n").rows_accepted == 1


def test_to_portfolio_markets_deduplicates_by_market() -> None:
    result = parse_csv(HEADER + "MKT_A,YES,1,0.5\nMKT_A,NO,2,0.5\nMKT_B,YES,1,0.3\n")
    markets = to_portfolio_markets(result.legs)
    assert [m["market_id"] for m in markets] == ["MKT_A", "MKT_B"]
    assert markets[0]["p_yes"] == pytest.approx(0.5)


def test_conflicting_prices_refused() -> None:
    result = parse_csv(HEADER + "MKT_A,YES,1,0.5\nMKT_A,NO,1,0.6\n")
    with pytest.raises(ImportError_, match="p_yes contradictoires"):
        to_portfolio_markets(result.legs)


def test_conflicting_observation_time_refused() -> None:
    csv_text = (HEADER.replace("p_yes", "p_yes,observed_at")
                + "MKT_A,YES,1,0.5,2026-12-15T10:00:00Z\n"
                + "MKT_A,NO,1,0.5,2026-12-15T11:00:00Z\n")
    result = parse_csv(csv_text)
    with pytest.raises(ImportError_, match="observed_at contradictoires"):
        to_portfolio_markets(result.legs)


def test_to_portfolio_legs_shape() -> None:
    result = parse_csv(HEADER + "MKT_A,YES,10,0.4\n")
    legs = to_portfolio_legs(result.legs)
    assert legs == [{"market_id": "MKT_A", "side": 1, "quantity": 10.0, "unit_cost": 0.4}]


def test_too_many_rows_refused() -> None:
    rows = "".join(f"MKT_{i},YES,1,0.5\n" for i in range(1005))
    with pytest.raises(ImportError_, match="plus de 1000 lignes"):
        parse_csv(HEADER + rows)


def test_import_feeds_api_schema_end_to_end() -> None:
    """L'import doit produire un portefeuille acceptable par l'API v1."""
    from api.schemas import PortfolioInput

    result = parse_csv(HEADER + "MKT_A,YES,10,0.4\nMKT_B,NO,5,0.7\n")
    portfolio = PortfolioInput(
        as_of=result.as_of,
        horizon="1d",
        markets=to_portfolio_markets(result.legs),
        legs=to_portfolio_legs(result.legs),
    )
    assert len(portfolio.markets) == 2
    assert len(portfolio.legs) == 2
