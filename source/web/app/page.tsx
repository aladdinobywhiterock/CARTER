import Link from "next/link";

import { Badge } from "../components/Badge";

const SCOPE = [
  ["Ordres", "aucune route, aucun client, aucun SDK"],
  ["Signature", "aucune clé privée, aucun paquet de signature installé"],
  ["Fonds", "aucun dépôt, retrait, approbation ou transfert"],
  ["Compte de marché", "aucune écriture ; seules des lectures authentifiées"],
] as const;

export default function HomePage() {
  return (
    <main>
      <h1 style={{ fontSize: "1.8rem", margin: "0 0 0.25rem" }}>
        Analyse de risque Polymarket, en lecture seule
      </h1>
      <p style={{ color: "var(--ink-muted)", marginTop: 0, maxWidth: "46rem" }}>
        POLYRISK calcule des bornes d&apos;exposition, une valeur en risque et une
        shortfall attendue à partir d&apos;un portefeuille déclaré. Le calcul est
        déterministe et reproductible : même entrée, même empreinte, même
        résultat. La plateforme ne passe aucun ordre et ne touche à aucun fonds.
      </p>

      <section style={{ marginTop: "2rem" }}>
        <h2 style={{ fontSize: "1.05rem" }}>Périmètre par construction</h2>
        <table>
          <thead>
            <tr>
              <th scope="col">Capacité</th>
              <th scope="col">État dans POLYRISK</th>
            </tr>
          </thead>
          <tbody>
            {SCOPE.map(([capability, state]) => (
              <tr key={capability}>
                <td>{capability}</td>
                <td style={{ color: "var(--ink-muted)" }}>{state}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section style={{ marginTop: "2rem" }}>
        <h2 style={{ fontSize: "1.05rem" }}>Commencer</h2>
        <ol style={{ paddingLeft: "1.2rem" }}>
          <li>
            <Link href="/import">Importer un portefeuille</Link> — fichier CSV
            (marché, côté, quantité, prix).
          </li>
          <li>
            Lire le rapport de risque : statut, qualité de donnée, périmètre de
            validité.
          </li>
          <li>
            Consulter la <Link href="/status">page d&apos;état</Link> pour savoir ce
            qui est actif, indisponible ou bloqué dans cet environnement.
          </li>
        </ol>
      </section>

      <section
        style={{
          background: "var(--surface-sunken)",
          border: "1px solid var(--rule)",
          borderRadius: "6px",
          marginTop: "2.5rem",
          padding: "1rem 1.25rem",
        }}
      >
        <h2 style={{ fontSize: "1rem", marginTop: 0 }}>
          Ce que ces chiffres ne sont pas <Badge status="unvalidated" label="portée limitée" />
        </h2>
        <p style={{ marginBottom: 0, color: "var(--ink-muted)", maxWidth: "46rem" }}>
          Les bornes d&apos;ES sont des bornes, pas des estimations ponctuelles. La
          corrélation n&apos;est jamais inventée : sans matrice déclarée, les
          métriques qui en dépendent restent explicitement indisponibles. Un
          statut « non validé » signifie que le calcul est reproductible, pas
          qu&apos;il a été revu par un analyste.
        </p>
      </section>
    </main>
  );
}
