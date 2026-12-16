import type { ReportStatus } from "./types";

/**
 * Affichage d'un statut.
 *
 * Un statut inconnu n'est jamais rendu comme « validé » : le pire cas est
 * toujours choisi, pour éviter qu'une donnée manquante ressemble à un succès.
 */
export function statusLabel(status: string): string {
  switch (status) {
    case "validated":
      return "validé";
    case "unvalidated":
      return "non validé";
    case "unavailable":
      return "indisponible";
    case "stale":
      return "périmé";
    case "repaired":
      return "corrigé (réparation déclarée)";
    case "ok":
      return "ok";
    default:
      return status;
  }
}

export function statusTone(status: string): "ok" | "warn" | "danger" | "neutral" {
  if (status === "validated" || status === "ok" || status === "fresh") return "ok";
  if (status === "stale" || status === "repaired" || status === "unvalidated") return "warn";
  if (status === "unavailable" || status === "empty" || status === "crossed") return "danger";
  return "neutral";
}

const TONE_VAR: Record<string, string> = {
  ok: "var(--ok)",
  warn: "var(--warn)",
  danger: "var(--danger)",
  neutral: "var(--ink-muted)",
};

export function toneColor(status: string): string {
  return TONE_VAR[statusTone(status)] ?? TONE_VAR.neutral!;
}

/** Un statut de rapport manquant ne doit jamais être affiché comme validé. */
export function coerceReportStatus(value: unknown): ReportStatus {
  if (value === "validated" || value === "unvalidated" || value === "unavailable"
      || value === "stale" || value === "repaired") {
    return value;
  }
  return "unavailable";
}
