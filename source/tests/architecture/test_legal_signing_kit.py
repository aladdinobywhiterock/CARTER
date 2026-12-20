"""Kit de signature électronique : modèles non signés et contrat du dossier.

Le kit ne remplace pas les signatures : les modèles PDF ne contiennent aucun
champ pré-rempli, et le dossier reste EN ATTENTE. Le générateur est testé sans
exiger reportlab (dépendance uniquement de la machine qui prépare les modèles).
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "LEGAL_SIGNING_KIT_v0.6.6"
DOSSIER = ROOT / "LEGAL_SIGNATURE_DOSSIER_v0.6.6.md"
SCRIPT = ROOT / "scripts" / "legal_templates.py"


def _load():
    spec = importlib.util.spec_from_file_location("legal_templates", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_kit_contains_all_templates_and_readme():
    for document_id in (f"J-{number}" for number in range(1, 9)):
        assert (KIT / f"{document_id}.pdf").is_file(), document_id
    assert (KIT / "README.md").is_file()


def test_templates_are_pdf_and_carry_no_presumed_signature():
    for document_id in (f"J-{number}" for number in range(1, 9)):
        data = (KIT / f"{document_id}.pdf").read_bytes()
        assert data.startswith(b"%PDF"), document_id
        assert b"/Sig" not in data and b"/ByteRange" not in data, document_id


def test_generator_declares_the_eight_document_ids_without_signed_fields():
    module = _load()
    assert set(module.DOCUMENTS) == {f"J-{number}" for number in range(1, 9)}
    for document_id, spec in module.DOCUMENTS.items():
        sections = spec["sections"]
        assert any("Version" in item for item in sections), document_id
        assert any("Date" in item for item in sections), document_id
        assert any("Signature" in item or "Signatures" in item for item in sections), document_id


def test_readme_states_no_signature_acquired_and_esign_limits():
    source = (KIT / "README.md").read_text(encoding="utf-8")
    assert "aucune signature ni validation acquise" in source
    assert "signature électronique qualifiée" in source
    assert "NO-GO" in source
    assert "polyrisk" in source  # compte technique de test, pas un signataire


def test_dossier_still_lists_all_rows_as_pending():
    source = DOSSIER.read_text(encoding="utf-8")
    rows = [line for line in source.splitlines() if re.match(r"\| J-\d \|", line)]
    assert len(rows) == 8
    for row in rows:
        assert row.strip().endswith("EN ATTENTE |"), row
