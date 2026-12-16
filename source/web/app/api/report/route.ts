import { NextResponse } from "next/server";

import { ApiError, createRiskReport } from "../../../lib/api";
import { apiConfig } from "../../../lib/config";
import type { PortfolioInput } from "../../../lib/types";

/**
 * Relais serveur vers `POST /v1/risk-reports`.
 *
 * Le jeton reste côté serveur : le navigateur n'envoie que le portefeuille. Le
 * corps est retransmis tel quel après vérification de forme grossière ; la
 * validation stricte (Pydantic, `extra="forbid"`) est faite par l'API.
 */
export const dynamic = "force-dynamic";

const MAX_BODY_BYTES = 2 * 1024 * 1024;

function fail(status: number, code: string, message: string, details: string[] = []) {
  return NextResponse.json({ error: { code, message, details } }, { status });
}

export async function POST(request: Request): Promise<NextResponse> {
  const declared = request.headers.get("content-length");
  if (declared && Number(declared) > MAX_BODY_BYTES) {
    return fail(413, "payload_too_large", "portefeuille trop volumineux");
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return fail(400, "invalid_json", "corps JSON invalide");
  }
  if (typeof body !== "object" || body === null || !("portfolio" in body)) {
    return fail(400, "validation_error", "champ « portfolio » requis");
  }

  let config;
  try {
    config = apiConfig();
  } catch (error) {
    return fail(500, "server_misconfigured", (error as Error).message);
  }

  try {
    const report = await createRiskReport(config, (body as { portfolio: PortfolioInput }).portfolio);
    return NextResponse.json(report, { status: 201 });
  } catch (error) {
    if (error instanceof ApiError) {
      return fail(error.status === 0 ? 502 : error.status, error.code, error.message, error.details);
    }
    return fail(502, "upstream_error", (error as Error).message);
  }
}
