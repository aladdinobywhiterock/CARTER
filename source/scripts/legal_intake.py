#!/usr/bin/env python3
"""Intégration d'un document juridique/DPO signé dans le dossier de qualification.

Un document n'est accepté que s'il porte les quatre éléments exigés par le
dossier : version, date, responsable et signature. Le script copie le document
dans `LEGAL_SIGNED/` puis remplace la ligne J-x correspondante du tableau de
suivi par la référence du fichier reçu. Il ne déclare jamais une porte G0/G1/G2
validée : la décision globale reste sous la responsabilité humaine.

Usage :
    python scripts/legal_intake.py --id J-1 --file signed-go-decision.md

Sortie 0 si le document est intégré, 1 s'il est incomplet, 2 si l'entrée est
invalide (identifiant inconnu, fichier absent).
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
DOSSIER = ROOT / "LEGAL_SIGNATURE_DOSSIER_v0.6.6.md"
SIGNED_DIR = ROOT / "LEGAL_SIGNED"

VALID_IDS = frozenset({f"J-{number}" for number in range(1, 9)})

# Chaque champ doit apparaître avec une valeur non vide sur sa ligne.
_REQUIRED_FIELDS = {
    "version": r"^\s*[-*]?\s*Version\s*:\s*\S",
    "date": r"^\s*[-*]?\s*Date\s*:\s*\S",
    "responsable": r"^\s*[-*]?\s*(?:Responsable|Auteur|DPO)\b[^:]*:\s*\S",
    "signature": r"^\s*[-*]?\s*Signature[^:]*:\s*\S",
}


def missing_fields(text: str) -> list[str]:
    """Retourne les champs obligatoires absents ou vides."""
    missing = []
    for field, pattern in _REQUIRED_FIELDS.items():
        if not re.search(pattern, text, flags=re.MULTILINE | re.IGNORECASE):
            missing.append(field)
    return missing


def _row_pattern(document_id: str) -> re.Pattern[str]:
    return re.compile(rf"^(?P<prefix>\|\s*{re.escape(document_id)}\s*\|)(?P<rest>.*)$",
                      flags=re.MULTILINE)


def mark_received(dossier_text: str, document_id: str,
                  reference: str, date: str) -> str:
    """Remplace la ligne J-x par une ligne reçue, sans toucher aux autres."""
    pattern = _row_pattern(document_id)
    match = pattern.search(dossier_text)
    if match is None:
        raise KeyError(document_id)
    cells = [cell.strip() for cell in match.group("rest").strip("|").split("|")]
    # cells : document, version, date, responsable, signature, état
    cells[-1] = f"REÇU — `{reference}`"
    if date:
        cells[2] = date
    new_row = f"| {document_id} |" + "|".join(f" {cell} " for cell in cells) + "|"
    return dossier_text[:match.start()] + new_row + dossier_text[match.end():]


def intake(document_id: str, source: Path, *, dossier: Path = DOSSIER,
           signed_dir: Path = SIGNED_DIR,
           clock: Callable[[], str] | None = None) -> Path:
    if document_id not in VALID_IDS:
        raise ValueError(f"identifiant inconnu : {document_id}")
    if not source.is_file():
        raise FileNotFoundError(source)
    text = source.read_text(encoding="utf-8")
    missing = missing_fields(text)
    if missing:
        raise ValueError("champs obligatoires manquants : " + ", ".join(missing))
    signed_dir.mkdir(parents=True, exist_ok=True)
    target = signed_dir / f"{document_id}{source.suffix}"
    shutil.copyfile(source, target)
    try:
        reference = target.relative_to(ROOT).as_posix()
    except ValueError:
        reference = target.name
    date = clock() if clock else ""
    dossier_text = dossier.read_text(encoding="utf-8")
    dossier.write_text(mark_received(dossier_text, document_id, reference, date),
                       encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", required=True, help="J-1 .. J-8")
    parser.add_argument("--file", required=True, help="document signé reçu")
    parser.add_argument("--date", default="", help="date de signature (AAAA-MM-JJ)")
    args = parser.parse_args(argv)
    try:
        target = intake(args.id, Path(args.file),
                        clock=(lambda: args.date) if args.date else None)
    except FileNotFoundError as exc:
        print(f"ERREUR: fichier absent ({exc})", file=sys.stderr)
        return 2
    except (ValueError, KeyError) as exc:
        print(f"ERREUR: document refusé ({exc})", file=sys.stderr)
        return 1
    print(f"REÇU: {args.id} intégré dans {target.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
