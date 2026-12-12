"""Validations communes (privé). Aucune dépendance interne : importé par tous les sous-modules."""
from __future__ import annotations

import numpy as np

TOL = 1e-9


# -----------------------------------------------------------------------------
# Validation commune
# -----------------------------------------------------------------------------
def _vector(name: str, values, *, length: int | None = None,
            finite: bool = True, dtype=float) -> np.ndarray:
    arr = np.asarray(values, dtype=dtype)
    if arr.ndim != 1:
        raise ValueError(f"{name} doit être un vecteur 1D")
    if length is not None and len(arr) != length:
        raise ValueError(f"{name} doit contenir {length} valeurs")
    if finite and not np.isfinite(arr).all():
        raise ValueError(f"{name} doit contenir des valeurs finies")
    return arr


def _validate_states(states: np.ndarray) -> np.ndarray:
    s = np.asarray(states)
    if s.ndim != 2 or s.shape[0] == 0 or s.shape[1] == 0:
        raise ValueError("table d'états binaire non vide attendue")
    if not np.isin(s, (0, 1)).all():
        raise ValueError("les états doivent être binaires (0/1)")
    s = s.astype(np.int8, copy=False)
    if len(np.unique(s, axis=0)) != len(s):
        raise ValueError("états dupliqués : la table doit être canonique")
    return s


def _index(i, n: int) -> int:
    if isinstance(i, (bool, np.bool_)) or not isinstance(i, (int, np.integer)) or not 0 <= int(i) < n:
        raise ValueError(f"index de marché invalide : {i!r} (attendu 0..{n - 1})")
    return int(i)


def _side(value) -> int:
    if isinstance(value, (bool, np.bool_)) or value not in (-1, 1):
        raise ValueError("side doit être +1 (YES) ou -1 (NO)")
    return int(value)


def _alpha(value: float) -> float:
    value = float(value)
    if not np.isfinite(value) or not 0.0 < value < 1.0:
        raise ValueError("alpha doit appartenir à ]0, 1[")
    return value


def _constraint_members(args, n: int) -> list[int]:
    if len(args) != 1 or not isinstance(args[0], (list, tuple, np.ndarray)):
        raise ValueError("la contrainte de groupe attend une liste d'indices")
    raw = list(args[0])
    if not raw:
        raise ValueError("un groupe logique ne peut pas être vide")
    members = [_index(i, n) for i in raw]
    if len(set(members)) != len(members):
        raise ValueError("indices dupliqués dans une contrainte")
    return members


def _check_corr(matrix: np.ndarray) -> np.ndarray:
    """Valide une matrice de corrélation PSD ; ne répare jamais silencieusement."""
    m = np.asarray(matrix, dtype=float)
    if m.ndim != 2 or m.shape[0] == 0 or m.shape[0] != m.shape[1] or not np.isfinite(m).all():
        raise ValueError("matrice carrée, non vide et finie attendue")
    if not np.allclose(m, m.T, atol=TOL, rtol=0):
        raise ValueError("matrice non symétrique")
    if not np.allclose(np.diag(m), 1.0, atol=TOL, rtol=0):
        raise ValueError("diagonale de corrélation différente de 1")
    min_eig = float(np.linalg.eigvalsh((m + m.T) / 2).min())
    if min_eig < -TOL * max(1, len(m)):
        raise ValueError(f"matrice non PSD (valeur propre minimale={min_eig:.3g})")
    return (m + m.T) / 2
