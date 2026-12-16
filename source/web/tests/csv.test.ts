import assert from "node:assert/strict";
import test from "node:test";

import { CsvError, parseCsv, toPortfolio } from "../lib/csv.ts";

const MINIMAL = `market_id,side,quantity,p_yes
fed-cut,YES,10,0.6
fed-cut,NO,4,0.6`;

test("parse un CSV minimal", () => {
  const rows = parseCsv(MINIMAL);
  assert.equal(rows.length, 2);
  assert.equal(rows[0]!.market_id, "fed-cut");
  assert.equal(rows[0]!.side, 1);
  assert.equal(rows[1]!.side, -1);
  assert.equal(rows[0]!.unit_cost, null);
});

test("refuse une colonne obligatoire absente", () => {
  assert.throws(() => parseCsv("market_id,side,quantity\nm,YES,1"), CsvError);
});

test("refuse une colonne inconnue", () => {
  assert.throws(() => parseCsv("market_id,side,quantity,p_yes,edge\nm,YES,1,0.5,9"), CsvError);
});

test("refuse un fichier vide", () => {
  assert.throws(() => parseCsv(""), CsvError);
});

test("refuse un côté inconnu avec le numéro de ligne", () => {
  assert.throws(
    () => parseCsv("market_id,side,quantity,p_yes\nm,LONG,1,0.5"),
    (error: unknown) => error instanceof CsvError && error.line === 2,
  );
});

test("refuse une quantité non strictement positive", () => {
  assert.throws(() => parseCsv("market_id,side,quantity,p_yes\nm,YES,0,0.5"), CsvError);
  assert.throws(() => parseCsv("market_id,side,quantity,p_yes\nm,YES,-2,0.5"), CsvError);
});

test("refuse un prix hors [0, 1] et non fini", () => {
  assert.throws(() => parseCsv("market_id,side,quantity,p_yes\nm,YES,1,1.4"), CsvError);
  assert.throws(() => parseCsv("market_id,side,quantity,p_yes\nm,YES,1,abc"), CsvError);
});

test("refuse un horodatage sans fuseau", () => {
  assert.throws(
    () => parseCsv("market_id,side,quantity,p_yes,observed_at\nm,YES,1,0.5,2026-12-16T10:00:00"),
    CsvError,
  );
});

test("accepte un horodatage avec fuseau", () => {
  const rows = parseCsv("market_id,side,quantity,p_yes,observed_at\nm,YES,1,0.5,2026-12-16T10:00:00Z");
  assert.equal(rows[0]!.observed_at, "2026-12-16T10:00:00Z");
});

test("ignore les lignes vides et accepte le point-virgule", () => {
  const rows = parseCsv("market_id;side;quantity;p_yes\n\nm;YES;1;0.5\n\n", ";");
  assert.equal(rows.length, 1);
});

test("accepte le BOM et les fins de ligne CRLF", () => {
  const rows = parseCsv("\uFEFFmarket_id,side,quantity,p_yes\r\nm,YES,1,0.5\r\n");
  assert.equal(rows.length, 1);
  assert.equal(rows[0]!.market_id, "m");
});

test("accepte les guillemets et virgules échappées", () => {
  const rows = parseCsv('market_id,side,quantity,p_yes\n"m,a",YES,1,0.5');
  assert.equal(rows[0]!.market_id, "m,a");
});

test("refuse un nombre de valeurs incohérent", () => {
  assert.throws(() => parseCsv("market_id,side,quantity,p_yes\nm,YES,1"), CsvError);
});

test("refuse plus de 1000 lignes", () => {
  const header = "market_id,side,quantity,p_yes\n";
  const body = Array.from({ length: 1001 }, (_, i) => `m${i},YES,1,0.5`).join("\n");
  assert.throws(() => parseCsv(header + body), CsvError);
});

test("déduplique les marchés et refuse les prix contradictoires", () => {
  const portfolio = toPortfolio(parseCsv(MINIMAL), {
    as_of: "2026-12-16T10:00:00Z",
    horizon: "1d",
    alpha: 0.95,
  });
  assert.equal(portfolio.markets.length, 1);
  assert.equal(portfolio.legs.length, 2);
  assert.equal(portfolio.markets[0]!.source, "user_import");

  assert.throws(
    () =>
      toPortfolio(
        parseCsv("market_id,side,quantity,p_yes\nm,YES,1,0.5\nm,NO,1,0.7"),
        { as_of: "2026-12-16T10:00:00Z", horizon: "1d", alpha: 0.95 },
      ),
    CsvError,
  );
});

test("complète unit_cost par le prix complémentaire du côté NON", () => {
  const portfolio = toPortfolio(parseCsv(MINIMAL), {
    as_of: "2026-12-16T10:00:00Z",
    horizon: "1d",
    alpha: 0.95,
  });
  const no = portfolio.legs.find((leg) => leg.side === -1)!;
  assert.equal(no.unit_cost, 0.4);
  const yes = portfolio.legs.find((leg) => leg.side === 1)!;
  assert.equal(yes.unit_cost, 0.6);
});

test("produit un portefeuille sans corrélation inventée", () => {
  const portfolio = toPortfolio(parseCsv(MINIMAL), {
    as_of: "2026-12-16T10:00:00Z",
    horizon: "1d",
    alpha: 0.95,
  });
  assert.equal(portfolio.correlation, null);
  assert.equal(portfolio.combo_rule, "unknown");
  assert.deepEqual(portfolio.constraints, []);
});
