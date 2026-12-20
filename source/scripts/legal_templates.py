#!/usr/bin/env python3
"""Génère les modèles PDF non signés du dossier J-1 à J-8 pour signature électronique.

Les documents produits sont des MODÈLES À SIGNER : aucun champ n'est pré-rempli
avec une signature, une date ou un responsable. Ils reprennent les rubriques de
`LEGAL_SIGNATURE_DOSSIER_v0.6.6.md`. Le circuit de signature recommandé est
décrit dans `LEGAL_SIGNING_KIT_v0.6.6/README.md` (LibreSign auto-hébergé).

Usage :
    python scripts/legal_templates.py [--output DIR]
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "LEGAL_SIGNING_KIT_v0.6.6"

DOCUMENTS: dict[str, dict[str, object]] = {
    "J-1": {
        "title": "Décision formelle (GO ou réserves motivées)",
        "owner": "Direction produit",
        "sections": [
            "Décision : ☐ GO  ☐ NO-GO  ☐ GO avec réserves (lister)",
            "Réserves motivées",
            "Version",
            "Date",
            "Responsable (nom, fonction)",
            "Signature",
        ],
    },
    "J-2": {
        "title": "Avis juridique",
        "owner": "Conseil juridique",
        "sections": [
            "Auteur (cabinet, nom, fonction)",
            "Marchés / juridictions couverts",
            "Qualification du service et restrictions",
            "Conclusion (GO / NO-GO / limites)",
            "Version",
            "Date",
            "Signature",
        ],
    },
    "J-3": {
        "title": "DPA (accord de traitement des données)",
        "owner": "DPO + responsable de traitement",
        "sections": [
            "Responsable de traitement",
            "Sous-traitants / hébergeur (AWS : région, KMS, S3)",
            "Catégories de données et finalité",
            "Durée, rétention, sort des données en fin de contrat",
            "Transferts hors UE et garanties",
            "Version",
            "Date",
            "Signatures (deux parties)",
        ],
    },
    "J-4": {
        "title": "DPIA / AIPD",
        "owner": "DPO",
        "sections": [
            "Responsable",
            "Nécessité de l'AIPD (motif)",
            "Risques identifiés et mesures (minimisation, WORM, KMS, effacement)",
            "Risques résiduels acceptés et par qui",
            "Conclusion",
            "Version",
            "Date",
            "Signature",
        ],
    },
    "J-5": {
        "title": "Validation formelle du DPO",
        "owner": "DPO",
        "sections": [
            "Périmètre validé : base légale / minimisation / rétention / effacement / DPA / DPIA / information des utilisateurs",
            "Réserves",
            "Version",
            "Date",
            "DPO (nom)",
            "Signature",
        ],
    },
    "J-6": {
        "title": "Décision G0 (données / périmètre)",
        "owner": "Responsable juridique/produit",
        "sections": [
            "Option retenue : ☐ accord écrit plateforme  ☐ option B (import utilisateur seul)",
            "Pays cibles et exclusions",
            "Décision : ☐ GO  ☐ NO-GO  ☐ réserves",
            "Version",
            "Date",
            "Responsable",
            "Signature",
        ],
    },
    "J-7": {
        "title": "Décision G1 (données personnelles / bêta)",
        "owner": "Responsable juridique + DPO",
        "sections": [
            "Base légale et finalité",
            "Rétention / effacement retenus",
            "DPA/AIPD référencés (J-3, J-4)",
            "Décision : ☐ GO  ☐ NO-GO  ☐ réserves",
            "Version",
            "Date",
            "Responsable",
            "Signature",
        ],
    },
    "J-8": {
        "title": "Décision G2 (offre publique / commerciale)",
        "owner": "Direction produit",
        "sections": [
            "Qualification juridique et juridiction",
            "CGU et avertissements (aucun conseil personnalisé, M6 désactivé)",
            "Décision : ☐ GO  ☐ NO-GO  ☐ réserves",
            "Version",
            "Date",
            "Responsable",
            "Signature",
        ],
    },
}


def _styles() -> dict:
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("TitleFR", parent=base["Title"], fontSize=16, leading=20),
        "body": ParagraphStyle("BodyFR", parent=base["BodyText"], fontSize=10, leading=14),
        "small": ParagraphStyle("SmallFR", parent=base["BodyText"], fontSize=8, leading=11,
                                textColor=colors.HexColor("#555555")),
        "label": ParagraphStyle("LabelFR", parent=base["BodyText"], fontSize=10,
                                leading=14, textColor=colors.black),
    }


def _fields(items: Iterable[str], styles: dict, paragraph) -> list:
    rows = []
    for item in items:
        rows.append([paragraph(item, styles["label"]), ""])
    return rows


def build_pdf(document_id: str, spec: dict[str, object], output: Path) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    styles = _styles()
    path = output / f"{document_id}.pdf"
    doc = SimpleDocTemplate(
        str(path), pagesize=A4,
        leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"POLYRISK v0.6.6 — {document_id} — {spec['title']}",
        author="POLYRISK",
        subject="Modèle à signer — aucune validation acquise",
    )
    story: list = [
        Paragraph(f"POLYRISK v0.6.6 — {document_id}", styles["title"]),
        Spacer(1, 4 * mm),
        Paragraph(f"<b>{spec['title']}</b>", styles["body"]),
        Spacer(1, 2 * mm),
        Paragraph(
            f"Responsable attendu : {spec['owner']}. Référence : "
            "LEGAL_SIGNATURE_DOSSIER_v0.6.6.md et QUALIFICATION_GATES_v0.6.6.md (issue #8).",
            styles["body"]),
        Spacer(1, 6 * mm),
    ]
    table = Table(_fields(spec["sections"], styles, Paragraph), colWidths=[70 * mm, 100 * mm])
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("LINEBELOW", (1, 0), (1, -1), 0.4, colors.HexColor("#999999")),
    ]))
    story.append(table)
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph(
        "MODÈLE À SIGNER — aucune signature, date ou validation n'est pré-remplie. "
        "Une ligne sans version, date, responsable et signature datée reste EN ATTENTE. "
        "La décision de production POLYRISK reste NO-GO.", styles["small"]))
    doc.build(story)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    for document_id, spec in DOCUMENTS.items():
        print(build_pdf(document_id, spec, output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
