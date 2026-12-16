import Link from "next/link";

/**
 * Bandeau de périmètre. Il est affiché sur toutes les pages et ne peut pas être
 * fermé : le caractère « lecture seule » n'est pas une option d'interface.
 */
export function ScopeBanner({ ingestionAuthorised }: { ingestionAuthorised: boolean }) {
  return (
    <div
      role="status"
      style={{
        background: "color-mix(in srgb, var(--ink) 6%, var(--surface))",
        borderBottom: "1px solid var(--rule)",
        fontSize: "0.82rem",
        padding: "0.5rem 1.5rem",
      }}
    >
      <strong>Lecture seule.</strong> Aucun ordre, aucune signature, aucun mouvement de
      fonds, aucune écriture de compte de marché.{" "}
      {ingestionAuthorised ? (
        <span style={{ color: "var(--warn)" }}>
          Collecte de données autorisée — vérifier la validation juridique G0.
        </span>
      ) : (
        <span style={{ color: "var(--warn)" }}>
          Collecte live désactivée (validation G0 non prononcée) ; seul l&apos;import
          utilisateur est actif.
        </span>
      )}
    </div>
  );
}

export function SiteHeader() {
  return (
    <header
      style={{
        alignItems: "baseline",
        borderBottom: "1px solid var(--rule)",
        display: "flex",
        flexWrap: "wrap",
        gap: "1.25rem",
        padding: "0.85rem 1.5rem",
      }}
    >
      <Link
        href="/"
        style={{ color: "var(--ink)", fontSize: "1.05rem", fontWeight: 700, textDecoration: "none" }}
      >
        POLYRISK
      </Link>
      <nav aria-label="Navigation principale" style={{ display: "flex", gap: "1rem", fontSize: "0.9rem" }}>
        <Link href="/import">Importer un portefeuille</Link>
        <Link href="/status">État du système</Link>
      </nav>
      <span style={{ color: "var(--ink-muted)", fontSize: "0.78rem", marginLeft: "auto" }}>
        v0.6.5 · formule 0.6.5
      </span>
    </header>
  );
}
