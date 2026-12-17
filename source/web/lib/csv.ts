/**
 * Import utilisateur (CSV) côté interface.
 *
 * Miroir volontairement minimal de `source/ingestion/importer.py` : mêmes
 * colonnes obligatoires, mêmes refus. Le serveur d'API revalide de toute façon ;
 * ce module existe pour donner un message d'erreur utilisable dans l'UI.
 */

import type { LegInput, MarketInput, PortfolioInput } from "./types";

export const REQUIRED_COLUMNS = ["market_id", "side", "quantity", "p_yes"] as const;
export const OPTIONAL_COLUMNS = ["unit_cost", "observed_at", "source", "rules_version_id"] as const;
export const MAX_ROWS = 1000;

export class CsvError extends Error {
  readonly line: number | null;

  constructor(message: string, line: number | null = null) {
    super(line === null ? message : `ligne ${line} : ${message}`);
    this.name = "CsvError";
    this.line = line;
  }
}

export interface Row {
  market_id: string;
  side: 1 | -1;
  quantity: number;
  p_yes: number;
  unit_cost: number | null;
  observed_at: string | null;
  source: string | null;
  rules_version_id: string | null;
}

function splitLine(line: string, delimiter: string): string[] {
  const cells: string[] = [];
  let current = "";
  let quoted = false;
  for (let i = 0; i < line.length; i += 1) {
    const char = line[i];
    if (quoted) {
      if (char === '"') {
        if (line[i + 1] === '"') {
          current += '"';
          i += 1;
        } else {
          quoted = false;
        }
      } else {
        current += char;
      }
      continue;
    }
    if (char === '"') {
      quoted = true;
    } else if (char === delimiter) {
      cells.push(current);
      current = "";
    } else {
      current += char;
    }
  }
  if (quoted) {
    throw new CsvError("guillemet non fermé");
  }
  cells.push(current);
  return cells.map((cell) => cell.trim());
}

function parseSide(text: string, line: number): 1 | -1 {
  const normalised = text.trim().toUpperCase();
  if (normalised === "YES" || normalised === "1" || normalised === "+1") return 1;
  if (normalised === "NO" || normalised === "-1") return -1;
  throw new CsvError(`côté invalide ${JSON.stringify(text)} (YES/NO/+1/-1 attendu)`, line);
}

function parseDecimal(text: string, field: string, line: number): number {
  if (text.trim() === "") {
    throw new CsvError(`${field} est vide`, line);
  }
  const value = Number(text);
  if (!Number.isFinite(value)) {
    throw new CsvError(`${field} n'est pas un nombre fini : ${JSON.stringify(text)}`, line);
  }
  return value;
}

export function parseCsv(text: string, delimiter = ","): Row[] {
  const cleaned = text.replace(/^\uFEFF/, "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const lines = cleaned.split("\n");
  const headerIndex = lines.findIndex((line) => line.trim() !== "");
  if (headerIndex === -1) {
    throw new CsvError("fichier vide : aucune ligne d'en-tête");
  }
  const header = splitLine(lines[headerIndex]!, delimiter).map((cell) => cell.toLowerCase());
  for (const column of REQUIRED_COLUMNS) {
    if (!header.includes(column)) {
      throw new CsvError(`colonne obligatoire absente : ${column}`);
    }
  }
  const known = new Set<string>([...REQUIRED_COLUMNS, ...OPTIONAL_COLUMNS]);
  for (const column of header) {
    if (column !== "" && !known.has(column)) {
      throw new CsvError(`colonne inconnue refusée : ${column}`);
    }
  }

  const rows: Row[] = [];
  for (let i = headerIndex + 1; i < lines.length; i += 1) {
    const raw = lines[i]!;
    if (raw.trim() === "") continue;
    const line = i + 1;
    const cells = splitLine(raw, delimiter);
    if (cells.length !== header.length) {
      throw new CsvError(`${cells.length} valeurs pour ${header.length} colonnes`, line);
    }
    const record: Record<string, string> = {};
    header.forEach((column, index) => {
      record[column] = cells[index] ?? "";
    });

    const marketId = record["market_id"]?.trim() ?? "";
    if (marketId === "") {
      throw new CsvError("market_id est vide", line);
    }
    const side = parseSide(record["side"] ?? "", line);
    const quantity = parseDecimal(record["quantity"] ?? "", "quantity", line);
    if (quantity <= 0) {
      throw new CsvError("quantity doit être strictement positive", line);
    }
    const pYes = parseDecimal(record["p_yes"] ?? "", "p_yes", line);
    if (pYes < 0 || pYes > 1) {
      throw new CsvError("p_yes doit être dans [0, 1]", line);
    }
    const unitCostRaw = record["unit_cost"]?.trim() ?? "";
    const unitCost = unitCostRaw === "" ? null : parseDecimal(unitCostRaw, "unit_cost", line);
    if (unitCost !== null && (unitCost < 0 || unitCost > 1)) {
      throw new CsvError("unit_cost doit être dans [0, 1]", line);
    }
    const observedRaw = record["observed_at"]?.trim() ?? "";
    if (observedRaw !== "" && Number.isNaN(new Date(observedRaw).getTime())) {
      throw new CsvError(`observed_at invalide : ${JSON.stringify(observedRaw)}`, line);
    }
    if (observedRaw !== "" && !/(Z|[+-]\d{2}:\d{2})$/.test(observedRaw)) {
      throw new CsvError("observed_at doit porter un fuseau (ex. 2026-12-16T10:00:00Z)", line);
    }
    rows.push({
      market_id: marketId,
      side,
      quantity,
      p_yes: pYes,
      unit_cost: unitCost,
      observed_at: observedRaw === "" ? null : observedRaw,
      source: record["source"]?.trim() || null,
      rules_version_id: record["rules_version_id"]?.trim() || null,
    });
    if (rows.length > MAX_ROWS) {
      throw new CsvError(`plus de ${MAX_ROWS} lignes : découper l'import`);
    }
  }
  if (rows.length === 0) {
    throw new CsvError("aucune ligne de données");
  }
  return rows;
}

export interface BuildOptions {
  as_of: string;
  horizon: string;
  alpha: number;
}

/**
 * Construit un `PortfolioInput` à partir des lignes importées.
 *
 * Un même marché ne peut pas recevoir deux prix différents : plutôt que de
 * choisir silencieusement le dernier, on refuse l'import.
 */
export function toPortfolio(rows: Row[], options: BuildOptions): PortfolioInput {
  const markets = new Map<string, MarketInput>();
  for (const row of rows) {
    const observedAt = row.observed_at ?? options.as_of;
    const existing = markets.get(row.market_id);
    if (existing) {
      if (existing.p_yes !== row.p_yes) {
        throw new CsvError(
          `prix contradictoires pour ${row.market_id} : ${existing.p_yes} et ${row.p_yes}`,
        );
      }
      if (existing.observed_at !== observedAt) {
        throw new CsvError(
          `horodatages contradictoires pour ${row.market_id} : `
            + `${existing.observed_at} et ${observedAt}`,
        );
      }
      continue;
    }
    markets.set(row.market_id, {
      market_id: row.market_id,
      p_yes: row.p_yes,
      observed_at: observedAt,
      source: row.source ?? "user_import",
      quality: "ok",
      rules_version_id: row.rules_version_id,
      source_snapshot_id: null,
    });
  }

  const legs: LegInput[] = rows.map((row) => ({
    market_id: row.market_id,
    side: row.side,
    quantity: row.quantity,
    unit_cost: row.unit_cost ?? (row.side === 1 ? row.p_yes : 1 - row.p_yes),
  }));

  return {
    as_of: options.as_of,
    horizon: options.horizon,
    alpha: options.alpha,
    combo_rule: "unknown",
    markets: [...markets.values()],
    legs,
    constraints: [],
    combos: [],
    correlation: null,
  };
}
