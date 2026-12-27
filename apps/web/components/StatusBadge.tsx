import type { Freshness } from "@/lib/types";

export function FreshnessBadge({ freshness }: { freshness: Freshness | null | undefined }) {
  if (!freshness) {
    return <span className="badge badge--stale">Unavailable</span>;
  }
  const status = freshness.status;
  const shortLabel = status === "current" ? "Current" : status === "delayed" ? "Delayed" : "Stale";
  return (
    <span
      className={`badge badge--${status}`}
      title={`Age ${freshness.age_hours.toFixed(1)} h from model initialisation (current ≤ ${freshness.fresh_after_hours} h, delayed ≤ ${freshness.delayed_after_hours} h)`}
      aria-label={`Data freshness: ${shortLabel}. ${freshness.age_hours.toFixed(1)} hours since model initialisation.`}
    >
      <span className="badge__dot" aria-hidden="true" />
      {shortLabel}
    </span>
  );
}

export function StatusPill({ status }: { status: string }) {
  const cls = status === "PUBLISHED" ? "ok" : status === "SUPERSEDED" ? "muted" : status === "FAILED" ? "bad" : "warn";
  return <span className={`pill pill--${cls}`}>{status}</span>;
}
