"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export class ApiClientError extends Error {
  status: number;
  code: string;
  details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    sp.set(key, String(value));
  }
  const query = sp.toString();
  return query ? `?${query}` : "";
}

export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const url = path.startsWith("/api/") ? path : `/api/v1${path}`;
  let response: Response;
  try {
    response = await fetch(url, {
      signal,
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") throw error;
    throw new ApiClientError(
      0,
      "network_error",
      "Could not reach the NWI API service. Check that the API server is running and try again.",
    );
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    const envelope = body as { error?: { code?: string; message?: string; details?: unknown } } | null;
    const err = envelope?.error;
    throw new ApiClientError(
      response.status,
      err?.code || "http_error",
      err?.message || `Request failed with HTTP ${response.status}.`,
      err?.details,
    );
  }
  const envelope = body as { data?: T } | null;
  if (!envelope || envelope.data === undefined) {
    throw new ApiClientError(response.status, "invalid_response", "The API returned an unexpected response shape.");
  }
  return envelope.data;
}

export interface UseApiState<T> {
  data: T | null;
  error: ApiClientError | null;
  loading: boolean;
  retry: () => void;
}

/** Fetch an API path and keep previous data while a new request is loading. */
export function useApi<T>(path: string | null): UseApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiClientError | null>(null);
  const [loading, setLoading] = useState<boolean>(Boolean(path));
  const [nonce, setNonce] = useState(0);
  const latestPath = useRef<string | null>(path);

  useEffect(() => {
    latestPath.current = path;
    if (!path) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    apiGet<T>(path, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setData(result);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as Error).name === "AbortError") return;
        const apiErr =
          err instanceof ApiClientError
            ? err
            : new ApiClientError(0, "unknown_error", (err as Error).message || "Request failed.");
        setError(apiErr);
        setLoading(false);
      });
    return () => controller.abort();
  }, [path, nonce]);

  const retry = useCallback(() => setNonce((n) => n + 1), []);
  return { data, error, loading, retry };
}
