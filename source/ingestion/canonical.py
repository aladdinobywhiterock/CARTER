"""Projection allowlist, hachage canonique et store content-addressed.

Deux règles non négociables (spec §2.4, §3) :

1. Un champ non explicitement autorisé n'est **jamais** persisté : la projection
   est une opération qui retranche, elle n'ajoute rien et ne devine rien.
2. Le hash SHA-256 est vérifié à la lecture : un payload modifié hors bande est
   détecté, ce qui rend `source_content` rejouable.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

# Motifs de clé refusés : mêmes familles que market.jsonb_has_sensitive_key,
# pour que l'ingestion et la base refusent les mêmes payloads.
_SENSITIVE_KEY = re.compile(
    r"(wallet|address|account|user|subject|email|phone|cookie|signature|secret|"
    r"owner|maker|taker|trader|funder|proxy|session|password|bearer|api_?key|private)",
    re.IGNORECASE,
)
_PUBLIC_TOKEN_KEY = re.compile(r"^(clob_?)?(token|asset)_?ids?$", re.IGNORECASE)
_EVM_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ProjectionError(ValueError):
    """Payload refusé : champ interdit ou contenu non sérialisable."""


def is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key)) and not bool(_PUBLIC_TOKEN_KEY.match(key))


def find_sensitive_paths(payload: Any, path: str = "") -> list[str]:
    """Chemins des clés/valeurs ressemblant à des données personnelles."""
    hits: list[str] = []
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            here = f"{path}.{key}" if path else str(key)
            if is_sensitive_key(str(key)):
                hits.append(here)
            hits.extend(find_sensitive_paths(value, here))
    elif isinstance(payload, (list, tuple)):
        for index, item in enumerate(payload):
            hits.extend(find_sensitive_paths(item, f"{path}[{index}]"))
    elif isinstance(payload, str):
        text = payload.strip()
        if _EVM_ADDRESS.match(text) or _EMAIL.match(text):
            hits.append(path or "<racine>")
    return hits


def assert_no_personal(payload: Any) -> None:
    hits = find_sensitive_paths(payload)
    if hits:
        raise ProjectionError(
            "payload de marché contenant des données personnelles : " + ", ".join(hits[:5])
        )


def project(payload: Mapping[str, Any], allowed: Iterable[str]) -> dict[str, Any]:
    """Ne conserve que `allowed`, sans compléter les champs absents."""
    keep = frozenset(allowed)
    return {k: v for k, v in payload.items() if k in keep}


def project_list(payloads: Iterable[Mapping[str, Any]],
                 allowed: Iterable[str]) -> list[dict[str, Any]]:
    return [project(item, allowed) for item in payloads]


def canonical_json(payload: Any) -> bytes:
    """Sérialisation stable : clés triées, sans NaN, sans espace superflu."""
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ProjectionError(f"payload non sérialisable : {exc}") from exc
    return text.encode("utf-8")


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def request_hash(method: str, host: str, path: str,
                 params: Mapping[str, Any] | None = None,
                 jsonrpc_method: str | None = None,
                 body: bytes | None = None) -> str:
    descriptor = {
        "method": method.upper(),
        "host": host.lower(),
        "path": path,
        "params": {str(k): str(v) for k, v in sorted((params or {}).items())},
        "jsonrpc": jsonrpc_method,
        "body_hash": content_hash(body) if body else None,
    }
    return content_hash(canonical_json(descriptor))


# ---------------------------------------------------------------------------
# Store content-addressed sur disque
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class StoredObject:
    content_hash: str
    uri: str
    payload_bytes: int
    content_type: str


@dataclass
class ContentStore:
    """Stockage adressé par contenu : deux écritures identiques ne dupliquent rien.

    Le store ne remplace pas un stockage objet WORM (DB-05) : il prouve la
    déduplication et l'intégrité locale, pas l'immuabilité gérée côté fournisseur.
    """

    root: Path
    content_type: str = "application/json"
    written: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, digest: str) -> Path:
        return self.root / digest[:2] / digest[2:4] / digest

    def put(self, data: bytes) -> StoredObject:
        digest = content_hash(data)
        path = self._path(digest)
        if path.exists():
            existing = path.read_bytes()
            if content_hash(existing) != digest:
                raise ProjectionError(f"collision ou corruption sur {digest}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self.written.append(digest)
        return StoredObject(
            content_hash=digest,
            uri=path.relative_to(self.root).as_posix(),
            payload_bytes=len(data),
            content_type=self.content_type,
        )

    def get(self, digest: str) -> bytes:
        path = self._path(digest)
        data = path.read_bytes()
        if content_hash(data) != digest:
            raise ProjectionError(f"payload corrompu : {digest}")
        return data

    def verify(self, digest: str) -> bool:
        try:
            self.get(digest)
        except (OSError, ProjectionError):
            return False
        return True
