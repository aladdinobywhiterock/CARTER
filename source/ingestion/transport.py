"""Transport HTTP borné, appliquant la politique d'egress à chaque requête.

Contraintes appliquées ici, avant tout paquet sortant :

- politique deny-by-default vérifiée pour (hôte, méthode, chemin, méthode JSON-RPC) ;
- redirections refusées (une redirection est un contournement de politique) ;
- taille de réponse bornée, lue avant toute désérialisation ;
- délai et nombre de tentatives bornés, avec backoff et respect de `Retry-After` ;
- aucune injection d'en-tête d'authentification par défaut : seules les sources
  publiques en lecture sont concernées.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

import httpx

from ingestion.canonical import content_hash, request_hash
from ingestion.egress import EgressDenied, EgressPolicy

DEFAULT_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_TIMEOUT_S = 15.0
DEFAULT_RETRIES = 3
BACKOFF_S = 0.5


class TransportError(RuntimeError):
    """Échec d'appel distant, distingué d'un refus de politique."""

    def __init__(self, message: str, *, status: int | None = None,
                 retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass(frozen=True)
class FetchResult:
    platform: str
    endpoint: str
    api_version: str
    host: str
    path: str
    method: str
    payload: Any
    raw: bytes
    content_hash: str
    request_hash: str
    observed_at: datetime
    http_status: int

    def __post_init__(self) -> None:
        if content_hash(self.raw) != self.content_hash:
            raise TransportError("hash de contenu incohérent avec le corps reçu")


@dataclass
class Transport:
    policy: EgressPolicy
    platform: str = "unknown"
    api_version: str = "v1"
    max_bytes: int = DEFAULT_MAX_BYTES
    timeout_s: float = DEFAULT_TIMEOUT_S
    retries: int = DEFAULT_RETRIES
    client: httpx.Client | None = None
    calls: int = 0

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = httpx.Client(
                follow_redirects=False,
                timeout=httpx.Timeout(self.timeout_s),
                headers={"User-Agent": "POLYRISK/0.6.5 (read-only risk analytics)",
                         "Accept": "application/json"},
            )

    # -- API publique ------------------------------------------------------
    def get_json(self, host: str, path: str,
                 params: Mapping[str, Any] | None = None) -> FetchResult:
        return self._request("GET", host, path, params=params)

    def rpc(self, host: str, method: str, params: list[Any] | None = None,
            path: str = "/") -> FetchResult:
        self.policy.check(host, "POST", path, jsonrpc_method=method)
        body = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []},
            separators=(",", ":"), sort_keys=True,
        ).encode("utf-8")
        return self._request(
            "POST", host, path, body=body, jsonrpc_method=method,
            content_type="application/json",
        )

    # -- Interne -----------------------------------------------------------
    def _request(self, method: str, host: str, path: str, *,
                 params: Mapping[str, Any] | None = None, body: bytes | None = None,
                 jsonrpc_method: str | None = None,
                 content_type: str | None = None) -> FetchResult:
        self.policy.check(host, method, path, jsonrpc_method=jsonrpc_method)
        digest = request_hash(method, host, path, params, jsonrpc_method, body)
        url = f"https://{host}{path}"
        last: TransportError | None = None
        for attempt in range(self.retries):
            retry_after: str | None = None
            retry_response = False
            try:
                # Stream the response: response.content buffers the entire body
                # before max_bytes can be checked, allowing an oversized upstream
                # response to exhaust worker memory.
                with self.client.stream(  # type: ignore[union-attr]
                    method, url, params=dict(params or {}), content=body,
                    headers={"Content-Type": content_type} if content_type else None,
                ) as response:
                    self.calls += 1
                    if response.is_redirect:
                        raise TransportError(
                            f"redirection refusée ({response.status_code}) vers "
                            f"{response.headers.get('location', '?')}", status=response.status_code,
                        )
                    if response.status_code in (429, 500, 502, 503, 504):
                        last = TransportError(
                            f"statut {response.status_code}", status=response.status_code,
                            retryable=True,
                        )
                        retry_after = response.headers.get("retry-after")
                        retry_response = True
                    elif response.status_code >= 400:
                        raise TransportError(
                            f"statut {response.status_code}", status=response.status_code
                        )
                    else:
                        declared_length = response.headers.get("content-length")
                        if declared_length is not None:
                            try:
                                if int(declared_length) > self.max_bytes:
                                    raise TransportError(
                                        f"réponse déclarée à {declared_length} octets au-delà "
                                        f"de la borne {self.max_bytes}",
                                        status=response.status_code,
                                    )
                            except ValueError:
                                # An invalid Content-Length is not trusted; the
                                # streaming byte counter below remains authoritative.
                                pass

                        declared = response.headers.get("content-type", "").split(";")[0].strip()
                        if declared and "json" not in declared:
                            raise TransportError(f"type de contenu refusé : {declared}")

                        raw_buffer = bytearray()
                        chunk_size = min(64 * 1024, self.max_bytes + 1)
                        for chunk in response.iter_bytes(chunk_size=chunk_size):
                            if len(raw_buffer) + len(chunk) > self.max_bytes:
                                raise TransportError(
                                    f"réponse au-delà de la borne {self.max_bytes} octets",
                                    status=response.status_code,
                                )
                            raw_buffer.extend(chunk)
                        raw = bytes(raw_buffer)
                        try:
                            payload = json.loads(raw)
                        except ValueError as exc:
                            raise TransportError(f"JSON invalide : {exc}") from exc
                        if jsonrpc_method is not None:
                            payload = self._unwrap_rpc(payload, jsonrpc_method)
                        return FetchResult(
                            platform=self.platform,
                            endpoint=path,
                            api_version=self.api_version,
                            host=host,
                            path=path,
                            method=method,
                            payload=payload,
                            raw=raw,
                            content_hash=content_hash(raw),
                            request_hash=digest,
                            observed_at=datetime.now(timezone.utc),
                            http_status=response.status_code,
                        )
            except httpx.HTTPError as exc:
                last = TransportError(f"{type(exc).__name__}: {exc}", retryable=True)
                self._sleep(attempt)
                continue

            if retry_response:
                self._sleep(attempt, retry_after=retry_after)
                continue
        raise last or TransportError("échec d'appel distant")

    @staticmethod
    def _unwrap_rpc(payload: Any, method: str) -> Any:
        if not isinstance(payload, dict):
            raise TransportError("réponse JSON-RPC non objet")
        error = payload.get("error")
        if error:
            raise TransportError(f"erreur JSON-RPC {method} : {error}")
        if "result" not in payload:
            raise TransportError(f"réponse JSON-RPC {method} sans résultat")
        return payload["result"]

    @staticmethod
    def _sleep(attempt: int, retry_after: str | None = None) -> None:
        delay = BACKOFF_S * (2 ** attempt)
        if retry_after:
            try:
                delay = max(delay, min(float(retry_after), 30.0))
            except ValueError:
                pass
        time.sleep(delay)

    def close(self) -> None:
        if self.client is not None:
            self.client.close()

    def __enter__(self) -> "Transport":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = ["Transport", "FetchResult", "TransportError", "EgressDenied"]
