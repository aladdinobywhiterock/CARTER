/**
 * Types du contrat API v1 (lecture seule).
 *
 * Ces types reflètent `source/api/schemas.py`. Un statut `unavailable` est
 * conservé tel quel : il n'est jamais converti en zéro par le frontend.
 */

export type MarketQuality = string;

export type ReportStatus =
  | "validated"
  | "unvalidated"
  | "unavailable"
  | "stale"
  | "repaired";

export interface Staleness {
  status: "fresh" | "stale" | "unknown";
  max_age_s: number | null;
  ttl_s: number;
  as_of: string;
}

export interface ErrorBody {
  code: string;
  message: string;
  details: string[] | null;
}

export interface ErrorEnvelope {
  error: ErrorBody;
  request_id: string;
}

export interface MarketInput {
  market_id: string;
  p_yes: number;
  observed_at: string;
  source: string;
  quality?: MarketQuality;
  rules_version_id?: string | null;
  source_snapshot_id?: string | null;
}

export interface LegInput {
  market_id: string;
  side: -1 | 1;
  quantity: number;
  unit_cost: number;
}

export interface ConstraintInput {
  kind: "implies" | "excludes" | "at_most_one" | "at_least_one" | "exactly_one";
  markets: string[];
}

export interface ComboInput {
  legs: [string, -1 | 1][];
  quantity: number;
  unit_cost: number;
}

export interface CorrelationInput {
  matrix: number[][];
  version: string;
  source: string;
}

export interface PortfolioInput {
  as_of: string;
  horizon: string;
  alpha: number;
  combo_rule: "all_or_nothing" | "product" | "unknown";
  markets: MarketInput[];
  legs: LegInput[];
  constraints: ConstraintInput[];
  combos: ComboInput[];
  correlation: CorrelationInput | null;
}

export interface BlockMetric {
  markets: string[];
  n_states: number;
  es_min: number | null;
  es_max: number | null;
  es_min_status: string;
  es_max_status: string;
  el_min: number | null;
  el_max: number | null;
}

export interface RiskMetrics {
  es_max: number | null;
  es_max_status: string;
  es_min: number | null;
  es_min_status: string;
  es_floor: number | null;
  blocks: BlockMetric[];
  elapsed_ms: number;
  n_equiv?: number | null;
  n_equiv_status?: string;
  n_eff_signal?: number | null;
  n_eff_signal_status?: string;
}

export interface ReportResponse {
  report_id: string;
  score_id: string;
  as_of: string;
  horizon: string;
  formula_version: string;
  status: ReportStatus;
  input_hash: string;
  input_snapshot_ids: string[];
  environment_id: string;
  data_quality: MarketQuality;
  staleness: Staleness;
  warnings: string[];
  metrics: RiskMetrics | Record<string, never>;
}

export interface AuditResponse {
  score_id: string;
  report_id: string;
  formula_version: string;
  input_hash: string;
  normalized_input_hash: string;
  as_of: string;
  horizon: string;
  environment_id: string;
  code_commit: string;
  code_commit_registered: boolean;
  python_version: string;
  numpy_version: string;
  scipy_version: string;
  data_snapshot_manifest: Record<string, unknown>[];
  input_snapshot_ids: string[];
  warnings: string[];
  tolerance_regime: string;
  review_status: "reviewed" | "unreviewed" | "not_applicable";
}

export interface ScenarioInput {
  kind: "correlation_stress" | "extreme_stress";
  delta: number | null;
  sides: (-1 | 1)[] | null;
}

export interface ScenarioRequest {
  portfolio: PortfolioInput;
  scenario: ScenarioInput;
}

/** Réponse de scénario : pas de schéma Pydantic, forme documentée en §2.5. */
export interface ScenarioResponse {
  as_of: string;
  horizon: string;
  formula_version: string;
  score_id: string;
  data_quality: MarketQuality;
  staleness: Staleness;
  status: ReportStatus;
  warnings: string[];
  metrics: Record<string, unknown>;
}

export interface LiquidityMetrics {
  requested_size?: number;
  max_slippage?: number;
  status?: string;
  reason?: string | null;
  executable_quantity?: number | null;
  executable_fraction?: number | null;
  vwap_sell?: number | null;
  gross_proceeds?: number | null;
  fees?: number | null;
  net_proceeds?: number | null;
  slippage?: number | null;
  flags?: string[];
  depth_at_slippage?: number | null;
}

export interface LiquidityResponse {
  market_id: string;
  as_of: string;
  observed_at: string;
  source: string;
  formula_version: string;
  data_quality: MarketQuality;
  staleness: Staleness;
  warnings: string[];
  metrics: LiquidityMetrics | Record<string, never>;
}

export interface MarketRulesResponse {
  market_id: string;
  formula_version: string;
  as_of: string;
  score_id: string;
  data_quality: MarketQuality;
  staleness: Staleness;
  status: string;
  rules_version_id: string | null;
  effective_rules_hash: string | null;
  warnings: string[];
}

export interface AmbiguitySignal {
  key: string;
  signal: number;
  weight: number;
  floor: boolean;
}

export interface AmbiguityResponse {
  market_id: string;
  formula_version: string;
  as_of: string;
  score_id: string;
  data_quality: MarketQuality;
  staleness: Staleness;
  status: string;
  signals: AmbiguitySignal[];
  warnings: string[];
}
