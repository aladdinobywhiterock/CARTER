"""Contrat du dossier de signatures juridiques/DPO (v0.6.6).

Le dossier est un modèle à signer, pas une preuve : aucune ligne ne peut être
marquée validée sans version, date, responsable et signature. Tant qu'aucune
signature n'est reçue, le dossier reste EN ATTENTE.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOSSIER = ROOT / "LEGAL_SIGNATURE_DOSSIER_v0.6.6.md"
GATES = ROOT / "QUALIFICATION_GATES_v0.6.6.md"


def _text() -> str:
    return DOSSIER.read_text(encoding="utf-8")


def test_dossier_lists_all_required_documents():
    source = _text()
    for doc in ("J-1", "J-2", "J-3", "J-4", "J-5", "J-6", "J-7", "J-8"):
        assert f"| {doc} |" in source, doc
    for keyword in ("Décision formelle", "Avis juridique", "DPA", "DPIA",
                    "Validation formelle du DPO", "Décision G0", "Décision G1",
                    "Décision G2"):
        assert keyword in source, keyword


def test_every_document_requires_version_date_owner_and_signature():
    source = _text()
    for doc in ("J-1", "J-2", "J-3", "J-4", "J-5", "J-6", "J-7", "J-8"):
        section = source.split(f"## {doc}", 1)[1].split("## ", 1)[0]
        assert "Version" in section and "Date" in section, doc
        assert "Signature" in section, doc
        assert "Responsable" in section or "DPO" in section or "Auteur" in section, doc


def test_no_signature_is_claimed_as_received():
    source = _text()
    assert "À SIGNER" in source and "aucune validation acquise" in source
    for line in source.splitlines():
        if re.match(r"\| J-\d \|", line):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            assert cells[-1] == "EN ATTENTE", line
            assert cells[2] == "—" and cells[3] == "—", line
            assert cells[5] == "—", line


def test_signature_dossier_is_referenced_by_the_qualification_gates():
    gates = GATES.read_text(encoding="utf-8")
    assert "LEGAL_SIGNATURE_DOSSIER_v0.6.6.md" in gates
    # La décision globale reste NO-GO tant que les signatures sont absentes.
    assert "**NO-GO production**" in gates


def test_dossier_does_not_contain_a_presumed_legal_validation():
    source = _text().lower()
    for forbidden in ("validé par le dpo", "avis favorable obtenu", "go prononcé"):
        assert forbidden not in source, forbidden
