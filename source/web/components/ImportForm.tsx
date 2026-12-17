"use client";

import { useState } from "react";

import { CsvError, parseCsv, toPortfolio, type Row } from "../lib/csv";
import type { ReportResponse } from "../lib/types";

const SAMPLE = `market_id,side,quantity,p_yes,unit_cost
fed-cut-march,YES,120,0.62,0.55
fed-cut-march,NO,40,0.62,0.58
cpi-below-3,NO,200,0.71,0.24`;

type Phase = "idle" | "parsing" | "submitting" | "done" | "error";

function isoNow(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function describeError(error: unknown): string {
  if (error instanceof CsvError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}

export function ImportForm() {
  const [text, setText] = useState("");
  const [alpha, setAlpha] = useState("0.95");
  const [phase, setPhase] = useState<Phase>("idle");
  const [message, setMessage] = useState<string | null>(null);
  const [preview, setPreview] = useState<Row[] | null>(null);
  const [report, setReport] = useState<ReportResponse | null>(null);

  function parse(): Row[] {
    const rows = parseCsv(text);
    setPreview(rows);
    return rows;
  }

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setMessage(null);
    setReport(null);
    setPhase("parsing");

    let rows: Row[];
    try {
      rows = parse();
    } catch (error) {
      setPhase("error");
      setMessage(describeError(error));
      return;
    }

    const alphaValue = Number(alpha);
    if (!Number.isFinite(alphaValue) || alphaValue <= 0 || alphaValue >= 1) {
      setPhase("error");
      setMessage("alpha doit être strictement entre 0 et 1");
      return;
    }

    let portfolio;
    try {
      portfolio = toPortfolio(rows, {
        as_of: isoNow(),
        horizon: "1d",
        alpha: alphaValue,
      });
    } catch (error) {
      setPhase("error");
      setMessage(describeError(error));
      return;
    }

    setPhase("submitting");
    try {
      const response = await fetch("/api/report", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ portfolio }),
      });
      const payload = (await response.json()) as
        | ReportResponse
        | { error?: { code?: string; message?: string; details?: string[] } };
      if (!response.ok) {
        const envelope = payload as { error?: { code?: string; message?: string; details?: string[] } };
        const details = envelope.error?.details?.join(" ; ") ?? "";
        throw new Error(
          `${envelope.error?.message ?? `échec HTTP ${response.status}`}${details ? ` (${details})` : ""}`,
        );
      }
      setReport(payload as ReportResponse);
      setPhase("done");
    } catch (error) {
      setPhase("error");
      setMessage((error as Error).message);
    }
  }

  const busy = phase === "submitting" || phase === "parsing";

  return (
    <form onSubmit={onSubmit} style={{ display: "grid", gap: "1rem", maxWidth: "52rem" }}>
      <div style={{ display: "grid", gap: "0.35rem" }}>
        <label htmlFor="csv">
          Portefeuille au format CSV — colonnes obligatoires :{" "}
          <code>market_id, side, quantity, p_yes</code>
        </label>
        <textarea
          id="csv"
          name="csv"
          rows={10}
          value={text}
          onChange={(event) => setText(event.target.value)}
          spellCheck={false}
          aria-describedby="csv-help"
          style={{ fontFamily: "var(--font-mono)", fontSize: "0.85rem" }}
        />
        <p id="csv-help" style={{ color: "var(--ink-muted)", fontSize: "0.82rem", margin: 0 }}>
          Colonnes optionnelles : <code>unit_cost, observed_at, source, rules_version_id</code>.
          Un même marché déclaré deux fois avec des prix différents est refusé, pas arbitré.
        </p>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <button type="button" onClick={() => setText(SAMPLE)}>
            Charger un exemple
          </button>
          <button
            type="button"
            onClick={() => {
              setText("");
              setPreview(null);
              setReport(null);
              setMessage(null);
              setPhase("idle");
            }}
          >
            Vider
          </button>
        </div>
      </div>

      <div style={{ display: "grid", gap: "0.35rem", maxWidth: "12rem" }}>
        <label htmlFor="alpha">Alpha (niveau de queue)</label>
        <input
          id="alpha"
          name="alpha"
          type="number"
          step="0.01"
          min="0.01"
          max="0.99"
          value={alpha}
          onChange={(event) => setAlpha(event.target.value)}
        />
      </div>

      <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
        <button type="submit" disabled={busy || text.trim() === ""}>
          {busy ? "Calcul en cours…" : "Calculer le rapport"}
        </button>
        <button type="button" onClick={() => { try { parse(); setMessage(null); } catch (error) { setMessage((error as Error).message); setPhase("error"); } }} disabled={text.trim() === ""}>
          Vérifier le fichier
        </button>
      </div>

      {message !== null && (
        <p role="alert" style={{ color: "var(--danger)", margin: 0 }}>
          {message}
        </p>
      )}

      {preview !== null && phase !== "done" && (
        <section>
          <h2 style={{ fontSize: "0.95rem" }}>
            Aperçu — {preview.length} ligne{preview.length > 1 ? "s" : ""} acceptée
            {preview.length > 1 ? "s" : ""}
          </h2>
          <table>
            <thead>
              <tr>
                <th scope="col">Marché</th>
                <th scope="col">Côté</th>
                <th scope="col">Quantité</th>
                <th scope="col">p(oui)</th>
                <th scope="col">Coût unitaire</th>
              </tr>
            </thead>
            <tbody>
              {preview.slice(0, 20).map((row, index) => (
                <tr key={`${row.market_id}-${row.side}-${index}`}>
                  <td>{row.market_id}</td>
                  <td>{row.side === 1 ? "OUI" : "NON"}</td>
                  <td>{row.quantity}</td>
                  <td>{row.p_yes}</td>
                  <td>{row.unit_cost ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {preview.length > 20 && (
            <p style={{ color: "var(--ink-muted)", fontSize: "0.82rem" }}>
              20 premières lignes affichées sur {preview.length}.
            </p>
          )}
        </section>
      )}

      {report !== null && phase === "done" && (
        <section aria-live="polite">
          <h2 style={{ fontSize: "1rem" }}>Rapport calculé</h2>
          <p style={{ margin: "0 0 0.5rem" }}>
            Identifiant <code>{report.report_id}</code> —{" "}
            <a href={`/report/${report.report_id}`}>ouvrir la vue détaillée</a>
          </p>
          <pre style={{ margin: 0 }}>{JSON.stringify(report, null, 2)}</pre>
        </section>
      )}
    </form>
  );
}
