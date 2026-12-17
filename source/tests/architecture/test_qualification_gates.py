"""Contrat du dossier de qualification G0/G1/G2 (v0.6.6).

Le dossier doit rester un document de preuves : chaque porte a des critères
mesurables, des artefacts et un état. Aucune porte ne peut être déclarée
validée sans preuve ; la décision courante reste NO-GO production.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOSSIER = ROOT / "QUALIFICATION_GATES_v0.6.6.md"


def _text() -> str:
    return DOSSIER.read_text(encoding="utf-8")


def test_dossier_defines_the_three_gates_with_measurable_criteria():
    source = _text()
    for gate in ("## G0 —", "## G1 —", "## G2 —"):
        assert gate in source, gate
    for gate in ("G0-1", "G1-1", "G2-1"):
        assert gate in source, gate
    assert "Preuve attendue" in source and "Artefact" in source and "État" in source
    assert "Décision courante : **NO-GO production**" in source


def test_dossier_does_not_claim_any_gate_is_validated():
    source = _text()
    for gate in ("G0", "G1", "G2"):
        row = re.search(rf"\| {gate} \|[^\n]*", source)
        assert row is not None, gate
        assert "EN ATTENTE" in row.group(0), row.group(0)
        assert "VALIDÉE" not in row.group(0).replace("NON VALIDÉE", ""), row.group(0)
    # Chaque ligne de critère porte un état explicite, jamais vide.
    for line in source.splitlines():
        if re.match(r"\| G[012]-\d+ \|", line):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            assert cells[-1], line


def test_dossier_names_aws_dependencies_as_pending():
    source = _text()
    for requirement in ("KMS", "RDS IAM", "Object Lock", "CloudTrail"):
        assert requirement in source, requirement
    assert source.count("EN ATTENTE") >= 8


def test_dossier_is_referenced_by_the_migration_guide():
    guide = (ROOT / "MIGRATION_GUIDE_v0.6.5.md").read_text(encoding="utf-8")
    assert "QUALIFICATION_GATES_v0.6.6.md" in guide
