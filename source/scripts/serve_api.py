#!/usr/bin/env python3
"""Point d'entrée de déploiement de l'API POLYRISK v1.

L'application (`api.app`) ne dépend d'aucun SDK cloud : l'anneau de clés KMS
est construit ici, à partir des références de clés de l'environnement, puis
injecté dans `create_app(kms_keyring=...)`. Ce module vit hors des paquets
scannés par les gardes read-only, comme les autres outils de déploiement.

Variables attendues en production :
    POLYRISK_ENV=production
    POLYRISK_KMS_KEY_RING='{"v1": "arn:aws:kms:...:key/..."}'
    POLYRISK_KMS_ACTIVE_KID=v1
    POLYRISK_REPORT_STORE_DSN=...

Sans anneau KMS en production, le démarrage est refusé : aucun repli sur le
secret HS256 de développement n'est possible.
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Any, Callable

from api.app import create_app
from api.kms_auth import keyring_from_env


def build_app(*, client: Any, environ: dict[str, str] | None = None) -> Any:
    """Construit l'application avec l'anneau KMS injecté par le déploiement."""
    env = os.environ if environ is None else environ
    keyring = None
    if env.get("POLYRISK_KMS_KEY_RING") or env.get("POLYRISK_ENV") == "production":
        keyring = keyring_from_env(client, env)
    return create_app(kms_keyring=keyring)


def make_app() -> Callable[[], Any]:
    """Fabrique uvicorn (`--factory`) : ouvre le client AWS au démarrage."""
    import boto3  # outil de déploiement uniquement ; interdit dans les paquets applicatifs

    def factory() -> Any:
        session = boto3.session.Session(
            region_name=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
        )
        return build_app(client=session.client("kms"))

    return factory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    try:
        import uvicorn
    except ImportError:
        print("ERREUR: uvicorn est requis pour servir l'API", file=sys.stderr)
        return 2
    try:
        factory = make_app()
        factory()  # échoue au démarrage si la clé KMS est indisponible
    except Exception as exc:  # noqa: BLE001 - refus de démarrage explicite
        print(f"ERREUR: démarrage refusé ({type(exc).__name__})", file=sys.stderr)
        return 1
    uvicorn.run(factory(), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
