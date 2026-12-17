"""Égress deny-by-default pour les connecteurs de lecture.

Le contrôle décisif est appliqué à l'exécution (spec §2.4, §11) : une analyse AST
n'est qu'un garde-fou. Chaque requête sortante est validée contre une politique
explicite `(hôte, méthode HTTP, chemin)` et, pour le RPC, contre une méthode
JSON-RPC autorisée. Tout le reste lève `EgressDenied` avant l'appel réseau.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

# Méthodes JSON-RPC d'écriture : refusées même si une politique les listait par
# erreur, et jamais ajoutables par configuration.
FORBIDDEN_JSONRPC = frozenset({
    "eth_sendRawTransaction", "eth_sendTransaction", "eth_sign", "eth_signTransaction",
    "eth_signTypedData", "eth_signTypedData_v4", "personal_sign", "personal_sendTransaction",
    "wallet_sendCTransaction", "eth_accounts",
})

WRITE_HTTP_METHODS = frozenset({"PUT", "PATCH", "DELETE"})


class EgressDenied(PermissionError):
    """Requête sortante refusée par la politique."""


@dataclass(frozen=True)
class Rule:
    host: str
    methods: frozenset[str]
    paths: tuple[str, ...]
    jsonrpc_methods: frozenset[str] = frozenset()
    note: str = ""

    def allows(self, host: str, method: str, path: str, jsonrpc: str | None) -> bool:
        if method.upper() not in self.methods:
            return False
        if not _host_matches(self.host, host):
            return False
        if not any(fnmatch.fnmatchcase(path, pattern) for pattern in self.paths):
            return False
        if jsonrpc is not None and jsonrpc not in self.jsonrpc_methods:
            return False
        return True


def _host_matches(pattern: str, host: str) -> bool:
    return fnmatch.fnmatchcase(host.lower(), pattern.lower())


@dataclass(frozen=True)
class EgressPolicy:
    rules: tuple[Rule, ...] = ()
    deny_hosts: tuple[str, ...] = ()

    def check(self, host: str, method: str, path: str,
              jsonrpc_method: str | None = None) -> None:
        """Lève `EgressDenied` si l'appel n'est pas explicitement autorisé."""
        host = (host or "").strip().lower()
        method = (method or "").strip().upper()
        if not host or "/" in host or ":" in host:
            raise EgressDenied(f"hôte invalide : {host!r}")
        if method in WRITE_HTTP_METHODS:
            raise EgressDenied(f"méthode HTTP d'écriture interdite : {method}")
        if jsonrpc_method is not None:
            if jsonrpc_method in FORBIDDEN_JSONRPC:
                raise EgressDenied(f"méthode JSON-RPC d'écriture interdite : {jsonrpc_method}")
            if not re.fullmatch(r"[a-z][a-zA-Z0-9_]{0,63}", jsonrpc_method):
                raise EgressDenied(f"nom de méthode JSON-RPC invalide : {jsonrpc_method!r}")
        if any(_host_matches(pattern, host) for pattern in self.deny_hosts):
            raise EgressDenied(f"hôte explicitement bloqué : {host}")
        for rule in self.rules:
            if rule.allows(host, method, path, jsonrpc_method):
                return
        raise EgressDenied(
            f"aucune règle n'autorise {method} {host}{path}"
            + (f" (jsonrpc {jsonrpc_method})" if jsonrpc_method else "")
        )

    def allowed(self, host: str, method: str, path: str,
                jsonrpc_method: str | None = None) -> bool:
        try:
            self.check(host, method, path, jsonrpc_method)
        except EgressDenied:
            return False
        return True


# ---------------------------------------------------------------------------
# Chargement du fichier de politique
# ---------------------------------------------------------------------------
def load_policy(path: str | Path) -> EgressPolicy:
    """Charge `ci/egress_policy.yaml` (sous-ensemble YAML explicite).

    Le parseur est volontairement minimal : une dépendance YAML complète n'est
    pas justifiée pour un fichier de configuration de 40 lignes, et un parseur
    restreint rend le comportement vérifiable sans outil externe. Il refuse tout
    ce qu'il ne comprend pas au lieu de l'ignorer.
    """
    text = Path(path).read_text(encoding="utf-8")
    return parse_policy(text)


_TOP_LEVEL = ("version", "deny_hosts", "rules")
_RULE_SCALARS = ("host", "note")
_RULE_LISTS = ("methods", "paths", "jsonrpc_methods")


def parse_policy(text: str) -> EgressPolicy:
    """Analyse le sous-ensemble documenté en tête de `ci/egress_policy.yaml`.

    Toute construction hors sous-ensemble (scalaire multi-ligne, ancrage,
    clé inconnue, indentation inattendue) lève `ValueError`.
    """
    deny: list[str] = []
    rules: list[Rule] = []
    section: str | None = None
    current: dict[str, Any] | None = None
    pending_list: str | None = None

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        body = line.strip()

        if indent == 0:
            if body.endswith(":"):
                name = body[:-1].strip()
                if name not in _TOP_LEVEL:
                    raise ValueError(f"ligne {lineno} : section inconnue {name!r}")
                section, current, pending_list = name, None, None
                continue
            key, sep, value = body.partition(":")
            if not sep:
                raise ValueError(f"ligne {lineno} : attendu 'clé: valeur'")
            if key.strip() not in _TOP_LEVEL:
                raise ValueError(f"ligne {lineno} : clé racine inconnue {key.strip()!r}")
            if key.strip() == "version":
                if _unquote(value).strip() != "1":
                    raise ValueError(f"ligne {lineno} : version de politique non supportée")
            section, current, pending_list = None, None, None
            continue

        if section == "deny_hosts":
            deny.append(_item(body, lineno))
            continue

        if section != "rules":
            raise ValueError(f"ligne {lineno} : indentation inattendue")

        if body.startswith("- "):
            entry = body[2:].strip()
            if pending_list is not None:
                current.setdefault(pending_list, []).append(_item(body, lineno))
                continue
            if ":" not in entry:
                raise ValueError(f"ligne {lineno} : entrée de liste sans clé")
            current = {}
            rules.append(current)  # type: ignore[arg-type]
            key, _, value = entry.partition(":")
            _assign(current, key.strip(), value.strip(), lineno)
            continue

        if current is None:
            raise ValueError(f"ligne {lineno} : clé hors d'une règle")
        key, sep, value = body.partition(":")
        if not sep:
            raise ValueError(f"ligne {lineno} : attendu 'clé: valeur'")
        key, value = key.strip(), value.strip()
        if not value:
            if key not in _RULE_LISTS:
                raise ValueError(f"ligne {lineno} : clé sans valeur {key!r}")
            pending_list = key
            current.setdefault(key, [])
            continue
        pending_list = None
        _assign(current, key, value, lineno)

    parsed: list[Rule] = []
    for index, item in enumerate(rules):
        if "host" not in item:
            raise ValueError(f"règle {index + 1} : hôte absent")
        unknown = set(item) - set(_RULE_SCALARS) - set(_RULE_LISTS)
        if unknown:
            raise ValueError(f"règle {index + 1} : clés inconnues {sorted(unknown)}")
        parsed.append(Rule(
            host=str(item["host"]),
            methods=frozenset(m.upper() for m in item.get("methods", [])),
            paths=tuple(item.get("paths", [])),
            jsonrpc_methods=frozenset(item.get("jsonrpc_methods", [])),
            note=str(item.get("note", "")),
        ))
    return EgressPolicy(tuple(parsed), tuple(deny))


def _assign(target: dict[str, Any], key: str, value: str, lineno: int) -> None:
    if key in ("methods", "paths", "jsonrpc_methods") and value.startswith("["):
        raw_items = _inline_list(value, lineno)
        target[key] = raw_items
        return
    if key not in _RULE_SCALARS:
        raise ValueError(f"ligne {lineno} : clé de règle inconnue {key!r}")
    target[key] = _unquote(value)


def _inline_list(value: str, lineno: int) -> list[str]:
    text = value.strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise ValueError(f"ligne {lineno} : liste en ligne non fermée")
    inner = text[1:-1].strip()
    if not inner:
        return []
    return [_unquote(part.strip()) for part in inner.split(",") if part.strip()]


def _item(body: str, lineno: int) -> str:
    if not body.startswith("- "):
        raise ValueError(f"ligne {lineno} : entrée de liste attendue")
    value = _unquote(body[2:].strip())
    if not value:
        raise ValueError(f"ligne {lineno} : valeur vide")
    return value


def _strip_comment(raw: str) -> str:
    """Retire un commentaire de fin de ligne, hors guillemets."""
    in_quote = False
    for index, char in enumerate(raw):
        if char == '"':
            in_quote = not in_quote
        elif char == "#" and not in_quote:
            return raw[:index].rstrip()
    return raw.rstrip()


def _unquote(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1]
    if text[:1] in ("|", ">", "&", "*", "{"):
        raise ValueError(f"construction YAML non supportée : {text[:1]}")
    return text
