/**
 * Contrôle de fuite de jeton dans le bundle navigateur.
 *
 * Lance après `next build`. Échoue si le jeton ou l'URL transmis au build
 * apparaît dans un fichier statique servi au navigateur.
 *
 * Usage : node scripts/check-bundle-secrets.mjs
 */
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";

const STATIC_DIR = join(process.cwd(), ".next", "static");

async function walk(dir) {
  const entries = await readdir(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...(await walk(full)));
    } else {
      files.push(full);
    }
  }
  return files;
}

async function main() {
  const token = process.env.POLYRISK_API_TOKEN ?? "";
  const needles = [
    ["POLYRISK_API_TOKEN", token],
    ["POLYRISK_API_URL", process.env.POLYRISK_API_URL ?? ""],
  ].filter(([, value]) => typeof value === "string" && value.length >= 8);

  if (needles.length === 0) {
    console.log("INFO: aucun secret fourni au build ; contrôle de fuite sans objet.");
    return 0;
  }

  let files;
  try {
    files = await walk(STATIC_DIR);
  } catch (error) {
    console.error(`ECHEC: impossible de lire ${STATIC_DIR} : ${error.message}`);
    return 2;
  }

  const leaks = [];
  for (const file of files) {
    const content = await readFile(file, "utf8");
    for (const [name, value] of needles) {
      if (content.includes(value)) {
        leaks.push(`${file} contient ${name}`);
      }
    }
  }

  if (leaks.length > 0) {
    console.error("ECHEC: secret présent dans le bundle navigateur");
    for (const leak of leaks) console.error(`  - ${leak}`);
    return 1;
  }
  console.log(`OK: aucun secret dans ${files.length} fichier(s) statique(s).`);
  return 0;
}

process.exit(await main());
