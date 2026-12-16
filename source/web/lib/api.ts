/**
 * Client de l'API POLYRISK v1 — lecture seule.
 *
 * Règles :
 *  - ce module n'expose que les routes de `api/app.py` ;
 *  - aucun jeton ne doit jamais atteindre le navigateur : le client est importé
 *    uniquement depuis des composants serveur (`import "server-only"` côté app) ;
 *  - une réponse `unavailable` n'est jamais transformée en valeur nulle.
 */

import type {
  AmbiguityResponse,
  AuditResponse,
  ErrorEnvelope,
  LiquidityResponse,
  MarketRulesResponse,
  PortfolioInput,
  ReportResponse,
  ScenarioRequest,
  ScenarioResponse,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: string[];

  constructor(status: number, code: string, message: string, details: string[] = []) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }

  /** Erreur d'authentification ou d'autorisation : l'UI doit le dire, pas la masquer. */
  get isAuth(): boolean {
    return this.status === 401 || this.status === 403;
  }

  /** Quota dépassé : l'appelant peut proposer de réessayer. */
  get isQuota(): boolean {
    return this.status === 429;
  }
}

export interface ApiConfig {
  baseUrl: string;
  token: string;
}

export interface RequestInitLike {
  method: string;
  headers: Record<string, string>;
  body?: string;
  cache: "no-store";
  signal: AbortSignal;
}

export type Fetcher = (url: string, init: RequestInitLike) => Promise<Response>;

const TIMEOUT_MS = 30_000;

function joinUrl(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, "")}${path}`;
}

async function request<T>(
  config: ApiConfig,
  path: string,
  init: { method: "GET" | "POST"; body?: unknown },
  fetcher: Fetcher,
): Promise<T> {
  const headers: Record<string, string> = {
    authorization: `Bearer ${config.token}`,
    accept: "application/json",
  };
  let body: string | undefined;
  if (init.body !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(init.body);
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetcher(joinUrl(config.baseUrl, path), {
      method: init.method,
      headers,
      body,
      cache: "no-store",
      signal: controller.signal,
    });
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    throw new ApiError(0, "network_error", `API injoignable : ${reason}`);
  } finally {
    clearTimeout(timer);
  }

  const text = await response.text();
  let parsed: unknown = null;
  if (text.length > 0) {
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new ApiError(
        response.status,
        "invalid_response",
        "réponse non JSON reçue de l'API",
      );
    }
  }

  if (!response.ok) {
    const envelope = parsed as Partial<ErrorEnvelope> | null;
    const body = envelope?.error;
    throw new ApiError(
      response.status,
      body?.code ?? "http_error",
      body?.message ?? `échec HTTP ${response.status}`,
      body?.details ?? [],
    );
  }
  if (parsed === null) {
    throw new ApiError(response.status, "empty_response", "réponse vide reçue de l'API");
  }
  return parsed as T;
}

export function createRiskReport(
  config: ApiConfig,
  portfolio: PortfolioInput,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<ReportResponse> {
  return request<ReportResponse>(
    config,
    "/v1/risk-reports",
    { method: "POST", body: { portfolio } },
    fetcher,
  );
}

export function getRiskReport(
  config: ApiConfig,
  reportId: string,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<ReportResponse> {
  return request<ReportResponse>(
    config,
    `/v1/risk-reports/${encodeURIComponent(reportId)}`,
    { method: "GET" },
    fetcher,
  );
}

export function getAudit(
  config: ApiConfig,
  scoreId: string,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<AuditResponse> {
  return request<AuditResponse>(
    config,
    `/v1/audit/${encodeURIComponent(scoreId)}`,
    { method: "GET" },
    fetcher,
  );
}

export function createScenario(
  config: ApiConfig,
  payload: ScenarioRequest,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<ScenarioResponse> {
  return request<ScenarioResponse>(
    config,
    "/v1/scenarios",
    { method: "POST", body: payload },
    fetcher,
  );
}

export function getLiquidity(
  config: ApiConfig,
  marketId: string,
  size: number,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<LiquidityResponse> {
  const query = new URLSearchParams({ size: String(size) });
  return request<LiquidityResponse>(
    config,
    `/v1/markets/${encodeURIComponent(marketId)}/liquidity?${query.toString()}`,
    { method: "GET" },
    fetcher,
  );
}

export function getMarketRules(
  config: ApiConfig,
  marketId: string,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<MarketRulesResponse> {
  return request<MarketRulesResponse>(
    config,
    `/v1/markets/${encodeURIComponent(marketId)}/rules`,
    { method: "GET" },
    fetcher,
  );
}

export function getMarketAmbiguity(
  config: ApiConfig,
  marketId: string,
  fetcher: Fetcher = globalThis.fetch as unknown as Fetcher,
): Promise<AmbiguityResponse> {
  return request<AmbiguityResponse>(
    config,
    `/v1/markets/${encodeURIComponent(marketId)}/ambiguity`,
    { method: "GET" },
    fetcher,
  );
}

/**
 * Les seules routes que ce client connaît. Sert de garde-fou testable : toute
 * route contenant un verbe d'écriture doit faire échouer la construction.
 */
export const ALLOWED_PATHS = [
  "/v1/risk-reports",
  "/v1/risk-reports/{id}",
  "/v1/scenarios",
  "/v1/markets/{id}/rules",
  "/v1/markets/{id}/ambiguity",
  "/v1/markets/{id}/liquidity",
  "/v1/audit/{score_id}",
] as const;

const WRITE_WORDS = ["order", "trade", "deposit", "withdraw", "transfer", "sign", "approve"];

export function assertReadOnlyPath(path: string): void {
  const lowered = path.toLowerCase();
  for (const word of WRITE_WORDS) {
    if (lowered.includes(word)) {
      throw new Error(`route d'écriture refusée : ${path}`);
    }
  }
}
