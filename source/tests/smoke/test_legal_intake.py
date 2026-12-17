"""Intégration contrôlée des documents juridiques/DPO signés.

Le script refuse tout document sans version, date, responsable et signature,
copie le document reçu dans LEGAL_SIGNED/ et met à jour la ligne J-x du dossier.
Il ne déclare jamais une porte validée.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "scripts" / "legal_intake.py"
DOSSIER = ROOT / "LEGAL_SIGNATURE_DOSSIER_v0.6.6.md"


def _load():
    spec = importlib.util.spec_from_file_location("legal_intake", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["legal_intake"] = module
    spec.loader.exec_module(module)
    return module


def _dossier_copy(tmp_path: Path) -> Path:
    target = tmp_path / "dosier.md"
    target.write_text(DOSSIER.read_text(encoding="utf-8"), encoding="utf-8")
    return target


SIGNED = """# Décision formelle GO — POLYRISK v0.6.6
- Version : 1.0
- Date : 2026-12-18
- Responsable : Direction produit (A. Martin)
- Décision : GO
- Signature : A. Martin
"""


def test_document_with_four_required_fields_is_integrated(tmp_path):
    module = _load()
    source = tmp_path / "decision.md"
    source.write_text(SIGNED, encoding="utf-8")
    dossier = _dossier_copy(tmp_path)
    signed_dir = tmp_path / "signed"
    target = module.intake("J-1", source, dossier=dossier, signed_dir=signed_dir)
    assert target.read_text(encoding="utf-8") == SIGNED
    updated = dossier.read_text(encoding="utf-8")
    row = next(line for line in updated.splitlines() if line.startswith("| J-1 |"))
    assert "REÇU" in row and "J-1.md" in row
    # Les autres lignes restent en attente.
    for pending in ("J-2", "J-3", "J-4", "J-5", "J-6", "J-7", "J-8"):
        line = next(line for line in updated.splitlines()
                    if line.startswith(f"| {pending} |"))
        assert line.rstrip().endswith("EN ATTENTE |"), line


def test_document_missing_signature_is_refused(tmp_path):
    module = _load()
    source = tmp_path / "no-signature.md"
    source.write_text("- Version : 1.0\n- Date : 2026-12-18\n"
                      "- Responsable : DPO\n- Signature :\n", encoding="utf-8")
    dossier = _dossier_copy(tmp_path)
    try:
        module.intake("J-5", source, dossier=dossier, signed_dir=tmp_path / "signed")
    except ValueError as exc:
        assert "signature" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("un document sans signature ne doit pas être intégré")
    assert "REÇU" not in dossier.read_text(encoding="utf-8")


def test_document_missing_version_date_or_owner_is_refused(tmp_path):
    module = _load()
    for missing_line in ("- Version : 1.0", "- Date : 2026-12-18",
                         "- Responsable : Direction produit (A. Martin)"):
        text = SIGNED.replace(missing_line, "")
        source = tmp_path / "partial.md"
        source.write_text(text, encoding="utf-8")
        dossier = _dossier_copy(tmp_path)
        try:
            module.intake("J-2", source, dossier=dossier, signed_dir=tmp_path / "signed")
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"document sans {missing_line!r} accepté")
        assert "REÇU" not in dossier.read_text(encoding="utf-8")


def test_unknown_document_id_is_refused(tmp_path):
    module = _load()
    source = tmp_path / "doc.md"
    source.write_text(SIGNED, encoding="utf-8")
    try:
        module.intake("J-9", source, dossier=_dossier_copy(tmp_path),
                      signed_dir=tmp_path / "signed")
    except ValueError as exc:
        assert "J-9" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("un identifiant inconnu doit être refusé")


def test_intake_never_marks_a_gate_as_validated(tmp_path):
    module = _load()
    source = tmp_path / "go.md"
    source.write_text(SIGNED, encoding="utf-8")
    dossier = _dossier_copy(tmp_path)
    module.intake("J-1", source, dossier=dossier, signed_dir=tmp_path / "signed")
    text = dossier.read_text(encoding="utf-8")
    assert "NO-GO" in text
    assert "J-6" in text and "EN ATTENTE" in text
    # Un seul document reçu ne change pas les lignes G0/G1/G2.
    assert not any(line.startswith("| G0 |") and "GO" in line.split("|")[-2]
                   for line in text.splitlines())


def test_mark_received_sets_reference_and_date(tmp_path):
    module = _load()
    text = DOSSIER.read_text(encoding="utf-8")
    updated = module.mark_received(text, "J-3", "LEGAL_SIGNED/J-3.pdf", "2026-12-18")
    row = next(line for line in updated.splitlines() if line.startswith("| J-3 |"))
    assert "LEGAL_SIGNED/J-3.pdf" in row and "2026-12-18" in row
    assert row.rstrip().endswith("|")
