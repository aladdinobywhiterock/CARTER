import assert from "node:assert/strict";
import test from "node:test";

import { ApiError, ALLOWED_PATHS, assertReadOnlyPath, getAudit, getLiquidity, getRiskReport } from "../lib/api.ts";
import { formatNumber, formatPercent, formatQuantity, formatTimestamp } from "../lib/format.ts";
import { coerceReportStatus, statusLabel, statusTone } from "../lib/status.ts";

const CONFIG = { baseUrl: "https://api.example.test/", token: "t0ken" };

function fetcher(
  status: number,
  body: unknown,
  sink: { url?: string; init?: { method: string; headers: Record<string, string> } } = {},
) {
  return async (url: string, init: { method: string; headers: Record<string, string> }) => {
    sink.url = url;
    sink.init = init;
    return new Response(typeof body === "string" ? body : JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  };
}

test("un null n'est jamais rendu comme zéro", () => {
  assert.equal(formatNumber(null), "—");
  assert.equal(formatNumber(undefined), "—");
  assert.equal(formatNumber(Number.NaN), "—");
  assert.equal(formatPercent(null), "—");
  assert.equal(formatQuantity(null), "—");
});

test("les nombres finis sont formatés", () => {
  assert.notEqual(formatNumber(0), "—");
  assert.equal(formatNumber(1234.5678, 2), "1\u202f234,57");
});

test("un horodatage invalide est renvoyé tel quel, jamais converti en maintenant", () => {
  assert.equal(formatTimestamp("pas une date"), "pas une date");
  assert.equal(formatTimestamp(null), "—");
  assert.equal(formatTimestamp("2026-12-16T10:00:00Z"), "2026-12-16 10:00:00 UTC");
});

test("un statut inconnu retombe sur indisponible, pas sur validé", () => {
  assert.equal(coerceReportStatus("validated"), "validated");
  assert.equal(coerceReportStatus("bogus"), "unavailable");
  assert.equal(coerceReportStatus(undefined), "unavailable");
  assert.equal(coerceReportStatus(null), "unavailable");
});

test("le ton d'un statut inconnu est neutre, jamais « ok »", () => {
  assert.equal(statusTone("validated"), "ok");
  assert.equal(statusTone("stale"), "warn");
  assert.equal(statusTone("unavailable"), "danger");
  assert.equal(statusTone("inconnu"), "neutral");
  assert.equal(statusLabel("validated"), "validé");
});

test("aucune route autorisée ne contient de verbe d'écriture", () => {
  for (const path of ALLOWED_PATHS) {
    assert.doesNotThrow(() => assertReadOnlyPath(path));
  }
});

test("une route d'écriture est refusée localement", () => {
  for (const path of ["/v1/orders", "/v1/withdraw", "/v1/sign", "/v1/approve", "/v1/trades"]) {
    assert.throws(() => assertReadOnlyPath(path), /route d'écriture refusée/);
  }
});

test("le client envoie le jeton en en-tête et jamais dans l'URL", async () => {
  const sink: { url?: string; init?: { method: string; headers: Record<string, string> } } = {};
  await getRiskReport(CONFIG, "rr_1", fetcher(200, { report_id: "rr_1" }, sink));
  assert.equal(sink.url, "https://api.example.test/v1/risk-reports/rr_1");
  assert.equal(sink.init?.headers["authorization"], "Bearer t0ken");
  assert.ok(!sink.url!.includes("t0ken"));
});

test("l'identifiant est encodé dans le chemin", async () => {
  const sink: { url?: string } = {};
  await getRiskReport(CONFIG, "../admin", fetcher(200, {}, sink));
  assert.equal(sink.url, "https://api.example.test/v1/risk-reports/..%2Fadmin");
});

test("une erreur d'enveloppe est convertie en ApiError typée", async () => {
  const body = { error: { code: "unauthenticated", message: "jeton expiré", details: [] }, request_id: "r" };
  await assert.rejects(getAudit(CONFIG, "s1", fetcher(401, body)), (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.status, 401);
    assert.equal(error.code, "unauthenticated");
    assert.equal(error.isAuth, true);
    return true;
  });
});

test("un quota dépassé est identifiable", async () => {
  const body = { error: { code: "quota_exceeded", message: "trop de requêtes", details: [] }, request_id: "r" };
  await assert.rejects(getAudit(CONFIG, "s1", fetcher(429, body)), (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.isQuota, true);
    return true;
  });
});

test("une réponse non JSON est refusée explicitement", async () => {
  await assert.rejects(getAudit(CONFIG, "s1", fetcher(200, "<html>")), (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.code, "invalid_response");
    return true;
  });
});

test("une réponse vide est refusée explicitement", async () => {
  await assert.rejects(getAudit(CONFIG, "s1", fetcher(200, "")), (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.code, "empty_response");
    return true;
  });
});

test("une panne réseau est signalée comme telle", async () => {
  const failing = async () => {
    throw new Error("ECONNREFUSED");
  };
  await assert.rejects(getAudit(CONFIG, "s1", failing), (error: unknown) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.status, 0);
    assert.equal(error.code, "network_error");
    return true;
  });
});

test("la liquidité transmet la taille en paramètre", async () => {
  const sink: { url?: string } = {};
  await getLiquidity(CONFIG, "m1", 250, fetcher(200, { market_id: "m1" }, sink));
  assert.equal(sink.url, "https://api.example.test/v1/markets/m1/liquidity?size=250");
});
