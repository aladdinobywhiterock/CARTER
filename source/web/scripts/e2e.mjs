/**
 * Test d'intégration réel : Next.js + API v1.
 *
 * Démarre l'API (uvicorn, port éphémère), puis `next start` sur un port
 * éphémère, et vérifie le parcours complet : import CSV -> relais serveur ->
 * rapport -> page de détail. Aucun mock : les deux serveurs sont réels.
 *
 * Usage : node scripts/e2e.mjs
 * Prérequis : `next build` déjà exécuté, API Python installée.
 */
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import net from "node:net";

const PYTHON = process.env.POLYRISK_PYTHON ?? "python";
const SOURCE_DIR = join(process.cwd(), "..");

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close(() => resolve(address.port));
    });
  });
}

async function waitFor(url, timeoutMs = 60_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url, { redirect: "manual" });
      if (response.status < 500) return;
    } catch {
      // serveur pas encore prêt
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`délai dépassé en attendant ${url}`);
}

function tail(child, limit = 4000) {
  let buffer = "";
  child.stdout?.on("data", (chunk) => {
    buffer = (buffer + chunk.toString()).slice(-limit);
  });
  child.stderr?.on("data", (chunk) => {
    buffer = (buffer + chunk.toString()).slice(-limit);
  });
  return () => buffer;
}

const failures = [];
function check(condition, message) {
  if (!condition) failures.push(message);
}

async function main() {
  const apiPort = await freePort();
  const webPort = await freePort();
  const token = "e2e-token-0123456789abcdef-0123456789";
  const secret = "e2e-secret-0123456789abcdef0123456789";

  const api = spawn(
    PYTHON,
    ["-c", "from api.auth import issue_token; print(issue_token(__import__('os').environ['POLYRISK_SECRET'], 'e2e', 'tenant-e2e', ['analyst'], ttl_s=3600))"],
    { cwd: SOURCE_DIR, env: { ...process.env, POLYRISK_SECRET: secret } },
  );
  const tokenOut = await new Promise((resolve, reject) => {
    let out = "";
    api.stdout.on("data", (chunk) => { out += chunk.toString(); });
    api.on("close", () => (out.trim() ? resolve(out.trim()) : reject(new Error("jeton non émis"))));
  });

  const apiServer = spawn(
    PYTHON,
    ["-m", "uvicorn", "api.app:create_app", "--factory", "--host", "127.0.0.1",
     "--port", String(apiPort), "--log-level", "warning"],
    { cwd: SOURCE_DIR, env: { ...process.env, POLYRISK_SECRET: secret, PYTHONUNBUFFERED: "1" } },
  );
  const apiLog = tail(apiServer);
  const webEnv = {
    ...process.env,
    POLYRISK_API_URL: `http://127.0.0.1:${apiPort}`,
    POLYRISK_API_TOKEN: tokenOut,
    POLYRISK_ENV_LABEL: "e2e",
  };
  const webServer = spawn(
    "node",
    ["node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", String(webPort)],
    { cwd: process.cwd(), env: webEnv },
  );
  const webLog = tail(webServer);

  const cleanupDirs = [];
  try {
    await waitFor(`http://127.0.0.1:${apiPort}/v1/risk-reports/probe`);
    await waitFor(`http://127.0.0.1:${webPort}/`);
    const base = `http://127.0.0.1:${webPort}`;

    const home = await fetch(`${base}/`);
    check(home.status === 200, `page d'accueil ${home.status}`);
    const homeHtml = await home.text();
    check(homeHtml.includes("Lecture seule"), "bandeau de périmètre absent de l'accueil");
    check(!/passer un ordre/i.test(homeHtml), "l'accueil promet un ordre");

    const importPage = await fetch(`${base}/import`);
    check(importPage.status === 200, `page d'import ${importPage.status}`);

    const statusPage = await fetch(`${base}/status`);
    check(statusPage.status === 200, `page d'état ${statusPage.status}`);
    const statusHtml = await statusPage.text();
    check(statusHtml.includes("État du système"), "page d'état sans titre");
    check(/bloqué|blocked/i.test(statusHtml), "page d'état sans statut bloqué");
    check(/G0|WORM|KMS/.test(statusHtml), "page d'état ne mentionne pas les blocages attendus");

    const now = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
    const portfolio = {
      as_of: now,
      horizon: "1d",
      alpha: 0.95,
      combo_rule: "unknown",
      markets: [
        { market_id: "e2e-a", p_yes: 0.62, observed_at: now, source: "user_import" },
        { market_id: "e2e-b", p_yes: 0.31, observed_at: now, source: "user_import" },
      ],
      legs: [
        { market_id: "e2e-a", side: 1, quantity: 120, unit_cost: 0.55 },
        { market_id: "e2e-b", side: -1, quantity: 200, unit_cost: 0.7 },
      ],
      constraints: [],
      combos: [],
      correlation: null,
    };

    const created = await fetch(`${base}/api/report`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ portfolio }),
    });
    check(created.status === 201, `relais /api/report ${created.status}`);
    if (created.status === 201) {
      const report = await created.json();
      check(typeof report.report_id === "string", "report_id absent");
      check(report.formula_version === "0.6.5", `formula_version ${report.formula_version}`);
      check(report.staleness?.status === "fresh", `staleness ${report.staleness?.status}`);
      check(Boolean(report.metrics?.es_max_status), "borne ES sans statut");

      const detail = await fetch(`${base}/report/${report.report_id}`);
      check(detail.status === 200, `page détail ${detail.status}`);
      const detailHtml = await detail.text();
      check(detailHtml.includes(report.score_id), "page détail sans score_id");
      check(detailHtml.includes("Bornes de shortfall attendue"), "page détail sans section de bornes");
    }

    const missing = await fetch(`${base}/report/rr_inexistant`);
    check(missing.status === 200, `page détail d'un rapport absent renvoie ${missing.status}`);
    const missingHtml = await missing.text();
    check(/indisponible|Rapport indisponible/i.test(missingHtml), "rapport absent affiché sans erreur");

    const bad = await fetch(`${base}/api/report`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ nope: true }),
    });
    check(bad.status === 400, `corps invalide renvoie ${bad.status}`);

    const writeRoute = await fetch(`${base}/api/report`, { method: "DELETE" });
    check([404, 405].includes(writeRoute.status), `DELETE /api/report renvoie ${writeRoute.status}`);

    const noToken = await fetch(`${base}/api/report/rr_1`);
    check([401, 404, 500].includes(noToken.status), `relais sans jeton ${noToken.status}`);
  } finally {
    for (const child of [webServer, apiServer]) {
      child.kill();
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
    for (const dir of cleanupDirs) {
      await rm(dir, { recursive: true, force: true });
    }
  }

  if (failures.length > 0) {
    console.error("ECHEC — parcours de bout en bout");
    for (const failure of failures) console.error(`  - ${failure}`);
    console.error("\n--- journal API ---\n" + apiLog());
    console.error("\n--- journal web ---\n" + webLog());
    return 1;
  }
  console.log(`OK: parcours réel API + Next.js vérifié sur ${webPort}`);
  return 0;
}

process.exit(await main().catch((error) => {
  console.error(`ECHEC: ${error.message}`);
  return 1;
}));
