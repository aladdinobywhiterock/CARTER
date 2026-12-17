import { apiConfig, environmentLabel } from "../../lib/config";
import { Badge } from "../../components/Badge";
import { formatTimestamp } from "../../lib/format";
import { getRiskReport } from "../../lib/api";

export const dynamic = "force-dynamic";

interface Check {
  name: string;
  status: "ok" | "unavailable" | "blocked";
  detail: string;
}

/**
 * État du système : chaque ligne dit ce qui est vérifié, et rien n'est déclaré
 * « ok » sans avoir réellement interrogé le composant.
 */
async function probe(): Promise<Check[]> {
  const checks: Check[] = [];

  const baseUrl = process.env.POLYRISK_API_URL;
  const tokenPresent = Boolean(process.env.POLYRISK_API_TOKEN);
  checks.push({
    name: "Configuration API",
    status: baseUrl && tokenPresent ? "ok" : "blocked",
    detail: baseUrl
      ? tokenPresent
        ? "POLYRISK_API_URL et POLYRISK_API_TOKEN sont définis"
        : "POLYRISK_API_TOKEN absent : aucune requête ne peut être authentifiée"
      : "POLYRISK_API_URL absent",
  });

  if (baseUrl && tokenPresent) {
    try {
      const config = apiConfig();
      const started = Date.now();
      try {
        await getRiskReport(config, "probe-does-not-exist");
        checks.push({
          name: "API v1",
          status: "ok",
          detail: `joignable en ${Date.now() - started} ms`,
        });
      } catch (error) {
        const status = (error as { status?: number }).status ?? 0;
        // 404 est le résultat attendu : l'API répond, l'identifiant n'existe pas.
        if (status === 404) {
          checks.push({
            name: "API v1",
            status: "ok",
            detail: `joignable en ${Date.now() - started} ms (sonde 404 attendue)`,
          });
        } else if (status === 401 || status === 403) {
          checks.push({
            name: "API v1",
            status: "blocked",
            detail: "jeton refusé par l'API",
          });
        } else {
          checks.push({
            name: "API v1",
            status: "unavailable",
            detail: (error as Error).message,
          });
        }
      }
    } catch (error) {
      checks.push({
        name: "API v1",
        status: "blocked",
        detail: (error as Error).message,
      });
    }
  } else {
    checks.push({
      name: "API v1",
      status: "unavailable",
      detail: "non interrogée : configuration incomplète",
    });
  }

  checks.push({
    name: "Collecte de données live",
    status: "blocked",
    detail:
      "désactivée : la validation juridique G0 conditionne tout accès aux "
      + "sources de marché (CGU Polymarket §4.2)",
  });
  checks.push({
    name: "WORM / Object Lock",
    status: "blocked",
    detail: "non provisionné dans cet environnement : la preuve d'immutabilité externe n'existe pas",
  });
  checks.push({
    name: "KMS / HSM",
    status: "blocked",
    detail: "non provisionné : le secret d'API provient de l'environnement, pas d'un HSM",
  });

  return checks;
}

export default async function StatusPage() {
  const checks = await probe();
  const now = formatTimestamp(new Date().toISOString());

  return (
    <main>
      <h1 style={{ fontSize: "1.5rem", margin: "0 0 0.25rem" }}>État du système</h1>
        <p style={{ color: "var(--ink-muted)", marginTop: 0 }}>
          Environnement <code>{environmentLabel()}</code> · vérifié le {now}
        </p>

        <table style={{ marginTop: "1.5rem" }}>
          <thead>
            <tr>
              <th scope="col">Composant</th>
              <th scope="col">État</th>
              <th scope="col">Constat</th>
            </tr>
          </thead>
          <tbody>
            {checks.map((check) => (
              <tr key={check.name}>
                <td style={{ whiteSpace: "nowrap" }}>{check.name}</td>
                <td><Badge status={check.status} /></td>
                <td style={{ color: "var(--ink-muted)" }}>{check.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>

        <section style={{ marginTop: "2rem", maxWidth: "48rem" }}>
          <h2 style={{ fontSize: "1rem" }}>Pourquoi des lignes « bloqué »</h2>
          <p style={{ color: "var(--ink-muted)" }}>
            Une ligne « bloqué » n&apos;est pas une panne : c&apos;est un composant
            qui n&apos;a pas été fourni (validation juridique, stockage immuable
            externe, gestion de clés matérielle). Il est affiché ici plutôt que
            masqué, parce qu&apos;un rapport de risque dont on ignore les
            dépendances non satisfaites n&apos;est pas auditable.
          </p>
        </section>
      </main>
  );
}
