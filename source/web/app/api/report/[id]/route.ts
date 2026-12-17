import { NextResponse } from "next/server";

import { ApiError, getAudit, getRiskReport } from "../../../../lib/api";
import { apiConfig } from "../../../../lib/config";

export const dynamic = "force-dynamic";

function fail(status: number, code: string, message: string) {
  return NextResponse.json({ error: { code, message, details: [] } }, { status });
}

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await context.params;
  if (!id || id.length > 128) {
    return fail(400, "validation_error", "identifiant invalide");
  }
  let config;
  try {
    config = apiConfig();
  } catch (error) {
    return fail(500, "server_misconfigured", (error as Error).message);
  }

  const wantsAudit = new URL(request.url).searchParams.get("audit") === "1";
  try {
    const payload = wantsAudit
      ? await getAudit(config, id)
      : await getRiskReport(config, id);
    return NextResponse.json(payload);
  } catch (error) {
    if (error instanceof ApiError) {
      return fail(error.status === 0 ? 502 : error.status, error.code, error.message);
    }
    return fail(502, "upstream_error", (error as Error).message);
  }
}
