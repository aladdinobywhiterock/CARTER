"""Ingestion POLYRISK — lecture seule, aucune écriture de marché.

- ``egress`` : politique deny-by-default appliquée à l'exécution.
- ``transport`` : client HTTP borné (retries, taille, sans redirection).
- ``canonical`` : projection allowlist, hash SHA-256, store content-addressed.
- ``sources`` : adaptateurs Gamma, CLOB, Data API, RPC Polygon.
- ``importer`` : import utilisateur CSV, adaptateur de première classe (option B).
"""
