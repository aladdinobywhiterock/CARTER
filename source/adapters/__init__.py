"""Adaptateurs de sortie (persistance PostgreSQL des rapports API v1).

Aucune capacite d'ordre, de signature ou de transfert. L'API ne les importe
jamais pour parler SQL directement : elle recoit le magasin par injection ou
par DSN d'environnement (voir ADR-0001).
"""
