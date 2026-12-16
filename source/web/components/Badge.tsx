export interface BadgeProps {
  status: string;
  label?: string;
}

import { statusLabel, statusTone } from "../lib/status";

const TONE: Record<string, { bg: string; fg: string; border: string }> = {
  ok: { bg: "color-mix(in srgb, var(--ok) 12%, transparent)", fg: "var(--ok)", border: "color-mix(in srgb, var(--ok) 45%, transparent)" },
  warn: { bg: "color-mix(in srgb, var(--warn) 14%, transparent)", fg: "var(--warn)", border: "color-mix(in srgb, var(--warn) 45%, transparent)" },
  danger: { bg: "color-mix(in srgb, var(--danger) 12%, transparent)", fg: "var(--danger)", border: "color-mix(in srgb, var(--danger) 45%, transparent)" },
  neutral: { bg: "var(--surface-sunken)", fg: "var(--ink-muted)", border: "var(--rule-strong)" },
};

export function Badge({ status, label }: BadgeProps) {
  const tone = TONE[statusTone(status)] ?? TONE.neutral!;
  return (
    <span
      style={{
        background: tone.bg,
        border: `1px solid ${tone.border}`,
        borderRadius: "999px",
        color: tone.fg,
        display: "inline-block",
        fontSize: "0.78rem",
        fontWeight: 600,
        letterSpacing: "0.02em",
        padding: "0.05rem 0.55rem",
        whiteSpace: "nowrap",
      }}
    >
      {label ?? statusLabel(status)}
    </span>
  );
}
