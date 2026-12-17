import "server-only";

import type { ApiConfig } from "./api";

/**
 * Configuration serveur uniquement.
 *
 * Le jeton d'API n'est jamais préfixé `NEXT_PUBLIC_` : il ne doit pas être
 * inclus dans le bundle navigateur. Ce fichier échoue explicitement si la
 * configuration manque, plutôt que de retomber silencieusement sur une valeur
 * par défaut — une UI qui affiche « aucun risque » par défaut serait dangereuse.
 */
export function apiConfig(): ApiConfig {
  const baseUrl = process.env.POLYRISK_API_URL;
  const token = process.env.POLYRISK_API_TOKEN;

  if (!baseUrl) {
    throw new Error("POLYRISK_API_URL est requis (ex. https://api.polyrisk.internal)");
  }
  if (!token) {
    throw new Error("POLYRISK_API_TOKEN est requis ; aucun jeton par défaut n'est accepté");
  }
  try {
    const parsed = new URL(baseUrl);
    if (parsed.protocol !== "https:" && parsed.hostname !== "127.0.0.1" && parsed.hostname !== "localhost") {
      throw new Error("POLYRISK_API_URL doit utiliser https hors développement local");
    }
  } catch (error) {
    throw new Error(`POLYRISK_API_URL invalide : ${(error as Error).message}`);
  }
  return { baseUrl, token };
}

export function environmentLabel(): string {
  return process.env.POLYRISK_ENV_LABEL ?? "local";
}

/** Tant que G0 n'est pas levé, l'UI doit l'afficher. */
export function isDataIngestionAuthorised(): boolean {
  return process.env.POLYRISK_DATA_INGESTION_AUTHORISED === "1";
}
