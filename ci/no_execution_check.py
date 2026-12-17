#!/usr/bin/env python3
"""Contrôle « aucune exécution » — exécutable en CI et hors CI.

Ce script échoue si le code applicatif contient une dépendance ou un appel
capable de passer un ordre, signer une transaction, déplacer des fonds ou écrire
dans un compte de marché. Il vérifie aussi que la politique d'egress est
chargeable et que les méthodes JSON-RPC d'écriture y sont absentes.

Il ne remplace pas le contrôle à l'exécution (proxy filtrant, deny-by-default) :
c'est un garde-fou, comme le dit la spec §2.3 « Contrôle de sécurité ».

Usage :
    python ci/no_execution_check.py [--root .]

Code de sortie : 0 si conforme, 1 si violation, 2 si le contrôle ne peut pas
s'exécuter (fichier manquant, dépendance absente) — un contrôle qui ne peut pas
s'exécuter ne doit jamais passer pour un succès.
"""
from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

FORBIDDEN_IMPORT_ROOTS = frozenset({
    "web3", "eth_account", "eth_keys", "eth_abi", "boto3", "botocore",
})
FORBIDDEN_ATTRIBUTE_CALLS = frozenset({
    "send_transaction", "send_raw_transaction", "sign_transaction",
    "sign_message", "sign_typed_data", "sendTransaction", "sendRawTransaction",
    "create_order", "post_order", "cancel_order", "place_order", "submit_order",
    "deposit", "withdraw", "transfer", "approve",
})
FORBIDDEN_JSONRPC = frozenset({
    "eth_sendRawTransaction", "eth_sendTransaction", "eth_sign",
    "eth_signTransaction", "eth_signTypedData", "eth_signTypedData_v4",
    "personal_sign", "personal_sendTransaction",
})

# Paquets JavaScript qui donneraient au frontend la capacité de signer ou de
# passer un ordre. Le frontend n'en a besoin d'aucun : il ne fait que relayer
# des requêtes HTTPS côté serveur Next.js.
FORBIDDEN_JS_PACKAGES = frozenset({
    "ethers", "web3", "viem", "wagmi", "@solana/web3.js", "@polymarket/clob-client",
    "@polymarket/sdk", "ccxt", "binance-api-node", "@project-serum/anchor",
})
# Chaînes qui, dans le code navigateur, signalent une intention d'écriture.
FORBIDDEN_JS_MARKERS = (
    "eth_sendRawTransaction", "eth_signTransaction", "personal_sign",
    "privateKey", "mnemonic", "signTypedData",
)


def scan_tree(*, root: Path) -> list[str]:
    packages = [root / name for name in ("polyrisk", "api", "ingestion", "adapters")
                if (root / name).is_dir()]
    if not packages:
        raise SystemExit(f"aucun paquet applicatif sous {root}")
    problems: list[str] = []
    for package in packages:
        for path in sorted(package.rglob("*.py")):
            problems.extend(_scan_file(path, root))
    return problems


def _scan_file(path: Path, root: Path) -> list[str]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    relative = path.relative_to(root).as_posix()
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".", 1)[0] in FORBIDDEN_IMPORT_ROOTS:
                    problems.append(f"{relative}:{node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".", 1)[0]
            if module in FORBIDDEN_IMPORT_ROOTS:
                problems.append(f"{relative}:{node.lineno}: from {node.module}")
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTE_CALLS:
            # Une référence non appelée reste un signal : on la refuse aussi.
            problems.append(f"{relative}:{node.lineno}: attribut {node.attr}")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_ATTRIBUTE_CALLS:
            problems.append(f"{relative}:{node.lineno}: identifiant {node.id}")
    return problems


def check_policy(path: Path) -> list[str]:
    if not path.is_file():
        raise SystemExit(f"politique d'egress absente : {path}")
    sys.path.insert(0, str(path.parents[1] / "source"))
    try:
        from ingestion.egress import load_policy  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - dépend de l'environnement
        raise SystemExit(f"impossible de charger ingestion.egress : {exc}") from exc
    policy = load_policy(path)
    problems: list[str] = []
    if not policy.rules:
        problems.append("politique d'egress vide : deny-by-default sans règle ne collecte rien")
    if not policy.deny_hosts:
        problems.append("aucun hôte explicitement bloqué (liste de refus attendue)")
    for rule in policy.rules:
        forbidden = sorted(rule.jsonrpc_methods & FORBIDDEN_JSONRPC)
        if forbidden:
            problems.append(f"règle {rule.host} autorise {forbidden}")
        for allowed in rule.paths:
            lowered = allowed.lower()
            if lowered.startswith(("/order", "/trade", "/auth", "/deposit", "/withdraw")):
                problems.append(f"règle {rule.host} expose un chemin d'écriture {allowed}")
    return problems


def scan_web(*, web: Path) -> list[str]:
    """Contrôle du frontend : ni dépendance de signature, ni intention d'écriture."""
    if not web.is_dir():
        return []
    problems: list[str] = []
    package_json = web / "package.json"
    if package_json.is_file():
        import json  # noqa: PLC0415

        manifest = json.loads(package_json.read_text(encoding="utf-8"))
        declared = set()
        for key in ("dependencies", "devDependencies", "optionalDependencies"):
            declared.update(manifest.get(key) or {})
        for name in sorted(declared & FORBIDDEN_JS_PACKAGES):
            problems.append(f"web/package.json: dépendance {name}")
    for path in sorted(web.rglob("*")):
        if not path.is_file():
            continue
        if any(part in {"node_modules", ".next", "dist", "out"} for part in path.parts):
            continue
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".mjs"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        relative = path.relative_to(web.parent).as_posix()
        for marker in FORBIDDEN_JS_MARKERS:
            if marker in text:
                problems.append(f"{relative}: marqueur {marker}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1] / "source"),
                        help="répertoire contenant polyrisk/, api/, ingestion/")
    parser.add_argument("--policy", default=str(Path(__file__).resolve().parent / "egress_policy.yaml"))
    parser.add_argument("--web", default="", help="répertoire du frontend (défaut: <root>/web)")
    args = parser.parse_args(argv)

    root = Path(args.root)
    web = Path(args.web) if args.web else root / "web"
    problems = scan_tree(root=root)
    problems.extend(check_policy(Path(args.policy)))
    problems.extend(scan_web(web=web))
    if problems:
        print("ECHEC: capacités d'écriture détectées", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("OK: aucune capacité d'écriture detectee (ordre, signature, fonds, ecriture de compte)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
