'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '@/lib/api';

/**
 * One fetch contract for every screen: data, error, loading, empty and stale are all reachable and
 * none of them is confusable with another.
 *
 * Pages used to spell this out inline and each got a different piece wrong — an error rendered as
 * an empty list, a `loading` that never cleared when the request failed, a poll that kept firing
 * after the review finished or after the tab unmounted. The rules below are those bugs.
 */
export interface ResourceOptions<T> {
  /** Re-fetch when one of these changes (same semantics as a useEffect dependency list). */
  deps?: unknown[];
  /** Interval in ms. Polling stops when `pollWhile` goes false, on a failure a retry cannot fix,
   *  and on unmount. A throttled poll waits for the server's Retry-After and carries on. */
  pollMs?: number | null;
  /** Keep polling only while this holds for the latest data — a review that is still running. */
  pollWhile?: (data: T) => boolean;
  /** What counts as "loaded, and there is nothing to show". Distinct from an error. */
  isEmpty?: (data: T) => boolean;
  /** Extra attempts for a request a retry can plausibly fix (network, 5xx, 429). */
  retries?: number;
}

export interface Resource<T> {
  data: T | null;
  /** Set only when there is nothing to show. A failed refresh keeps the data and sets stale. */
  error: ApiError | Error | null;
  /** True until the first request settles — so no screen can hang on a spinner. */
  isLoading: boolean;
  /** A refresh is in flight while the previous data is still on screen. */
  isReloading: boolean;
  isStale: boolean;
  isEmpty: boolean;
  refetch: () => void;
}

const BACKOFF_MS = [600, 1800];

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** A 404 or a 422 is still one in 600ms; only these statuses can be retried into success. */
function isRetryable(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  return error.isNetworkError || error.status === 429 || error.status >= 500;
}

function asError(err: unknown): ApiError | Error {
  if (err instanceof ApiError || err instanceof Error) return err;
  return new Error(String(err));
}

/**
 * How long to wait before the next poll after a refresh that a later attempt could plausibly fix.
 *
 * The server's own Retry-After wins because it knows when its window slides; without it a throttled
 * client's guess is "again in two seconds", which is how a rate limiter turns one reviewer into a
 * denial of service against themselves. Capped at two minutes so a long header cannot strand a tab.
 */
function resumeDelayMs(error: unknown, pollMs: number | null | undefined): number | null {
  if (!pollMs || !isRetryable(error)) return null;
  const asked = error instanceof ApiError ? error.retryAfterSeconds : null;
  if (asked && asked > 0) return Math.min(asked, 120) * 1000;
  return pollMs * 2;
}

function looksEmpty(data: unknown): boolean {
  if (Array.isArray(data)) return data.length === 0;
  if (data && typeof data === 'object') {
    const items = (data as { items?: unknown }).items;
    if (Array.isArray(items)) return items.length === 0;
  }
  return false;
}

export function useResource<T>(
  fetcher: () => Promise<T>,
  options: ResourceOptions<T> = {}
): Resource<T> {
  const { deps = [], pollMs = null, pollWhile, isEmpty, retries = 2 } = options;

  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [isReloading, setIsReloading] = useState(false);
  const [isStale, setIsStale] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);

  // The caller passes an inline arrow whose identity changes every render, so it lives in a ref:
  // a re-render must never look like a reason to fetch again.
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const pollWhileRef = useRef(pollWhile);
  pollWhileRef.current = pollWhile;
  // Read inside the async completion handler, where the render's `data` would be stale.
  const dataRef = useRef<T | null>(null);

  const refetch = useCallback(() => {
    setIsStale(false);
    setReloadToken((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function load(isRefresh: boolean) {
      if (isRefresh) setIsReloading(true);
      else setIsLoading(true);

      let lastError: unknown = null;
      for (let attempt = 0; attempt <= retries; attempt += 1) {
        try {
          const result = await fetcherRef.current();
          if (cancelled) return;
          dataRef.current = result;
          setData(result);
          setError(null);
          setIsStale(false);
          setIsLoading(false);
          setIsReloading(false);
          const keepPolling = pollMs && (!pollWhileRef.current || pollWhileRef.current(result));
          if (keepPolling) {
            timer = setTimeout(() => {
              if (!cancelled) void load(true);
            }, pollMs);
          }
          return;
        } catch (err) {
          lastError = err;
          if (!isRetryable(err) || attempt === retries) break;
          await sleep(BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)]);
        }
      }
      if (cancelled) return;
      setIsLoading(false);
      setIsReloading(false);
      const shown = dataRef.current;
      if (shown === null) {
        // Nothing on screen to keep, so this screen has an error to render, with Retry.
        setError(asError(lastError));
        return;
      }
      // Numbers already on screen stay on them — a failed refresh means "possibly out of date", not
      // "we lost the review" — and the watch goes on when what they describe is still moving. A 429
      // from the API's own limiter or a brief 5xx would otherwise freeze an ANALYZING review until a
      // human noticed and clicked Retry, which is the one thing a polling screen exists to avoid.
      // The wait honours the server's Retry-After. A non-retryable failure (404, 422, 401) stops
      // here on purpose instead: repeating it is the spinner this hook was written to kill.
      setIsStale(true);
      const watching = pollMs && (!pollWhileRef.current || pollWhileRef.current(shown));
      const resumeIn = watching ? resumeDelayMs(lastError, pollMs) : null;
      if (resumeIn) {
        timer = setTimeout(() => {
          if (!cancelled) void load(true);
        }, resumeIn);
      }
    }

    void load(false);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, reloadToken]);

  return {
    data,
    error,
    isLoading,
    isReloading,
    isStale,
    isEmpty: data !== null && (isEmpty ? isEmpty(data) : looksEmpty(data)),
    refetch,
  };
}
