"use client";

import type { ReactNode } from "react";

export function LoadingBlock({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="feedback feedback--loading" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function ErrorBlock({
  title = "Something went wrong",
  message,
  onRetry,
  details,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
  details?: ReactNode;
}) {
  return (
    <div className="feedback feedback--error" role="alert">
      <div>
        <strong>{title}</strong>
        <p>{message}</p>
        {details ? <div className="feedback__details">{details}</div> : null}
      </div>
      {onRetry ? (
        <button type="button" className="btn btn--secondary" onClick={onRetry}>
          Try again
        </button>
      ) : null}
    </div>
  );
}

export function EmptyBlock({ title, message, action }: { title: string; message: string; action?: ReactNode }) {
  return (
    <div className="feedback feedback--empty">
      <div>
        <strong>{title}</strong>
        <p>{message}</p>
      </div>
      {action}
    </div>
  );
}

export function StaleNotice({ status, label }: { status: string; label: string }) {
  if (status === "current") return null;
  return (
    <div className={`stale-notice stale-notice--${status}`} role="status">
      <strong>{status === "delayed" ? "Delayed data" : "Stale data"}:</strong> {label}. This run is shown
      with its age clearly labelled because a newer cycle may not be available yet.
    </div>
  );
}
