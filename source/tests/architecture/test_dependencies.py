"""Allowlist de dépendances : toute dépendance déclarée doit être justifiée.

Le test lit `ci/dependency_allowlist.toml` et `source/pyproject.toml`. Il échoue
si une dépendance déclarée n'est pas dans l'allowlist, ou si une dépendance
interdite apparaît dans l'arbre installé.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT.parent
ALLOWLIST = REPO / "ci" / "dependency_allowlist.toml"


def _name(spec: str) -> str:
    return re.split(r"[<=>!~ \[;]", spec, maxsplit=1)[0].strip().lower()


def _allowlist() -> dict[str, set[str]]:
    data = tomllib.loads(ALLOWLIST.read_text(encoding="utf-8"))
    return {section: {name.lower() for name in entries}
            for section, entries in data.items() if section != "policy"}


def test_allowlist_exists_and_is_not_empty() -> None:
    sections = _allowlist()
    for required in ("runtime", "api", "ingestion", "test"):
        assert sections.get(required), f"section {required} absente ou vide"
    assert sections.get("forbidden")


def test_every_declared_dependency_is_allowlisted() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = {_name(dep) for dep in project["dependencies"]}
    for group in project["optional-dependencies"].values():
        declared |= {_name(dep) for dep in group}
    allowlisted: set[str] = set()
    for name, names in _allowlist().items():
        if name != "forbidden":
            allowlisted |= names
    missing = sorted(declared - allowlisted)
    assert not missing, (
        "dépendances déclarées absentes de ci/dependency_allowlist.toml : "
        + ", ".join(missing)
    )


def test_no_forbidden_dependency_is_declared() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = {_name(dep) for dep in project["dependencies"]}
    for group in project["optional-dependencies"].values():
        declared |= {_name(dep) for dep in group}
    forbidden = _allowlist()["forbidden"]
    assert not (declared & forbidden), f"dépendances interdites déclarées : {sorted(declared & forbidden)}"


def test_installed_distribution_requirements_exclude_forbidden() -> None:
    """Les métadonnées du paquet installé ne exigent aucun paquet interdit.

    Le test ne regarde pas ce qui est importable sur la machine — un poste de
    développement peut héberger `boto3` pour un autre projet, et cela ne dit rien
    du dépôt. Ce qui compte est ce que `polyrisk-core` demande réellement
    d'installer ; le contrôle sur le code est dans `test_boundaries.py`.
    """
    from importlib import metadata

    try:
        requires = metadata.requires("polyrisk-core") or []
    except metadata.PackageNotFoundError:
        pytest.skip("polyrisk-core n'est pas installé dans cet environnement")

    forbidden = _allowlist()["forbidden"]
    offenders = sorted({_name(req) for req in requires} & forbidden)
    assert not offenders, f"dépendances interdites exigées par le paquet : {offenders}"


def test_runtime_dependencies_have_no_network_capability() -> None:
    """Le noyau pur ne dépend d'aucune bibliothèque réseau."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    runtime = {_name(dep) for dep in project["dependencies"]}
    assert runtime == {"numpy", "scipy"}, runtime
