import Link from "next/link";

import { Badge } from "../../../components/Badge";
import { getAudit, getRiskReport } from "../../../lib/api";
import { apiConfig } from "../../../lib/config";
import { formatNumber, formatTimestamp } from "../../../lib/format";
import type { AuditResponse, ReportResponse, RiskMetrics } from "../../../lib/types";

export const dynamic = "force-dynamic";

function isMetrics(value: unknown): value is RiskMetrics {
  return typeof value === "object" && value !== null && "es_max_status" in value;
}

function MetricRow({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <tr>
      <th scope="row" style={{ fontWeight: 500, textTransform: "none", letterSpacing: 0 }}>
        {label}
      </th>
      <td style={{ fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" }}>{value}</td>
      <td style={{ color: "var(--ink-muted)", fontSize: "0.85rem" }}>{note}</td>
    </tr>
  );
}

export default async function ReportPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;

  let report: ReportResponse | null = null;
  let audit: AuditResponse | null = null;
  let error: string | null = null;

  try {
    const config = apiConfig();
    report = await getRiskReport(config, id);
    audit = await getAudit(config, report.score_id);
  } catch (caught) {
    error = (caught as Error).message;
  }

  const metrics = report ? report.metrics : null;
  const typed = isMetrics(metrics) ? metrics : null;

  return (
    <main>
      <p style={{ margin: "0 0 0.25rem" }}>
        <Link href="/import">← nouvel import</Link>
      </p>
        <h1 style={{ fontSize: "1.5rem", margin: "0 0 0.25rem" }}>Rapport de risque</h1>
        <p style={{ color: "var(--ink-muted)", marginTop: 0 }}>
          Identifiant <code>{id}</code>
        </p>

        {error !== null && (
          <p role="alert" style={{ color: "var(--danger)" }}>
            Rapport indisponible : {error}
          </p>
        )}

        {report && (
          <>
            <section style={{ marginTop: "1.5rem" }}>
              <h2 style={{ fontSize: "1.05rem" }}>Traçabilité</h2>
              <table>
                <tbody>
                  <MetricRow
                    label="Statut du rapport"
                    value={report.status}
                    note="« validé » signifie reproductible et conforme au schéma, pas revu par un analyste"
                  />
                  <MetricRow
                    label="Qualité de donnée"
                    value={report.data_quality}
                    note="pire qualité parmi les marchés du portefeuille"
                  />
                  <MetricRow
                    label="Fraisceur"
                    value={report.staleness.status}
                    note={`as_of ${formatTimestamp(report.as_of)}`}
                  />
                  <MetricRow
                    label="Formule"
                    value={report.formula_version}
                    note="version du noyau pur utilisée"
                  />
                  <MetricRow
                    label="Horizon"
                    value={report.horizon}
                    note="horizon déclaré de l'analyse"
                  />
                  <MetricRow
                    label="score_id"
                    value={report.score_id}
                    note="empreinte du calcul, indépendante du locataire"
                  />
                  <MetricRow
                    label="input_hash"
                    value={report.input_hash.slice(0, 16) + "…"}
                    note="SHA-256 de l'entrée normalisée"
                  />
                  <MetricRow
                    label="Environnement"
                    value={report.environment_id}
                    note="identifiant de l'environnement de calcul"
                  />
                </tbody>
              </table>
            </section>

            {typed ? (
              <section style={{ marginTop: "2rem" }}>
                <h2 style={{ fontSize: "1.05rem" }}>Bornes de shortfall attendue</h2>
                <table>
                  <tbody>
                    <MetricRow
                      label="ES min"
                      value={formatNumber(typed.es_min)}
                      note={`statut : ${typed.es_min_status}`}
                    />
                    <MetricRow
                      label="ES max"
                      value={formatNumber(typed.es_max)}
                      note={`statut : ${typed.es_max_status}`}
                    />
                    <MetricRow
                      label="Plancher ES"
                      value={formatNumber(typed.es_floor)}
                      note="borne basse structurelle indépendante de la corrélation"
                    />
                    {typed.n_equiv !== undefined && (
                      <MetricRow
                        label="N_eq"
                        value={formatNumber(typed.n_equiv)}
                        note={`statut : ${typed.n_equiv_status ?? "—"} (nombre équivalent de paris indépendants)`}
                      />
                    )}
                    {typed.n_eff_signal !== undefined && (
                      <MetricRow
                        label="N_eff_signal"
                        value={formatNumber(typed.n_eff_signal)}
                        note={`statut : ${typed.n_eff_signal_status ?? "—"}`}
                      />
                    )}
                    <MetricRow
                      label="Temps de calcul"
                      value={`${formatNumber(typed.elapsed_ms, 0)} ms`}
                      note="mesure du solveur, pas de l'API"
                    />
                  </tbody>
                </table>

                {typed.blocks.length > 0 && (
                  <>
                    <h3 style={{ fontSize: "0.95rem", marginTop: "1.5rem" }}>
                      Décomposition par blocs logiques
                    </h3>
                    <p style={{ color: "var(--ink-muted)", fontSize: "0.85rem", marginTop: 0 }}>
                      Les bornes ne s&apos;additionnent pas entre blocs : chaque bloc
                      publie son propre intervalle.
                    </p>
                    <table>
                      <thead>
                        <tr>
                          <th scope="col">Marchés</th>
                          <th scope="col">États</th>
                          <th scope="col">ES min</th>
                          <th scope="col">ES max</th>
                        </tr>
                      </thead>
                      <tbody>
                        {typed.blocks.map((block) => (
                          <tr key={block.markets.join("|")}>
                            <td style={{ fontSize: "0.85rem" }}>{block.markets.join(", ")}</td>
                            <td>{block.n_states}</td>
                            <td>
                              {formatNumber(block.es_min)}{" "}
                              <span style={{ color: "var(--ink-muted)", fontSize: "0.78rem" }}>
                                {block.es_min_status}
                              </span>
                            </td>
                            <td>
                              {formatNumber(block.es_max)}{" "}
                              <span style={{ color: "var(--ink-muted)", fontSize: "0.78rem" }}>
                                {block.es_max_status}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </section>
            ) : (
              <p style={{ color: "var(--warn)", marginTop: "1.5rem" }}>
                Aucune métrique publiée pour ce rapport (statut {report.status}). Un
                zéro n&apos;est jamais substitué à une absence de calcul.
              </p>
            )}

            {report.warnings.length > 0 && (
              <section style={{ marginTop: "2rem" }}>
                <h2 style={{ fontSize: "1.05rem" }}>
                  Avertissements <Badge status="unvalidated" label={`${report.warnings.length}`} />
                </h2>
                <ul style={{ color: "var(--ink-muted)" }}>
                  {report.warnings.map((warning, index) => (
                    <li key={index}>{warning}</li>
                  ))}
                </ul>
              </section>
            )}

            {audit && (
              <section style={{ marginTop: "2rem" }}>
                <h2 style={{ fontSize: "1.05rem" }}>Piste d&apos;audit</h2>
                <table>
                  <tbody>
                    <MetricRow
                      label="Commit du code"
                      value={audit.code_commit === "" ? "non enregistré" : audit.code_commit.slice(0, 12)}
                      note={audit.code_commit_registered
                        ? "commit du code de calcul"
                        : "commit non fourni : la reproductibilité n'est pas prouvée par ce champ"}
                    />
                    <MetricRow
                      label="Python / NumPy / SciPy"
                      value={`${audit.python_version} / ${audit.numpy_version} / ${audit.scipy_version}`}
                      note="versions ayant produit le résultat"
                    />
                    <MetricRow
                      label="Régime de tolérance"
                      value={audit.tolerance_regime}
                      note="tolérance numérique documentée pour la reproductibilité"
                    />
                    <MetricRow
                      label="Revue"
                      value={audit.review_status}
                      note="« unreviewed » tant qu'aucun analyste n'a signé"
                    />
                  </tbody>
                </table>
                {audit.data_snapshot_manifest.length > 0 && (
                  <details style={{ marginTop: "0.75rem" }}>
                    <summary style={{ cursor: "pointer", fontSize: "0.9rem" }}>
                      Manifeste des instantanés ({audit.data_snapshot_manifest.length})
                    </summary>
                    <pre>{JSON.stringify(audit.data_snapshot_manifest, null, 2)}</pre>
                  </details>
                )}
              </section>
            )}
          </>
        )}
      </main>
  );
}
