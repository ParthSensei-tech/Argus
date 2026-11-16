'use client';

import React from 'react';
import { AlertCircle, RefreshCw, Inbox, CloudOff } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { LoadingSpinner } from '@/components/ui/spinner';

/**
 * The four states every data-driven screen has, rendered the same way.
 *
 * Pages used to invent their own: an error fell through to the empty list, so a judge saw
 * "no findings" from an API that was not answering. Here an error can only reach the screen as an
 * error, and "loaded and there is nothing here" is a different message with a next action on it.
 */

export function SkeletonBlock({ rows = 3, className = '' }: { rows?: number; className?: string }) {
  return (
    <div className={`space-y-3 ${className}`} aria-hidden="true">
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="h-16 animate-pulse rounded-xl border border-white/[0.06] bg-white/[0.04]"
        />
      ))}
    </div>
  );
}

export function ErrorBlock({
  error,
  onRetry,
  title = 'This could not be loaded',
}: {
  error: Error;
  onRetry?: () => void;
  title?: string;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-start gap-3 rounded-xl border border-red-500/30 bg-red-950/40 p-5"
    >
      <div className="flex items-start gap-3">
        <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-red-400" />
        <div>
          <p className="text-sm font-bold text-white">{title}</p>
          <p className="mt-1 max-w-prose text-xs leading-relaxed text-red-200/90">
            {error.message || 'The service did not explain the failure.'}
          </p>
        </div>
      </div>
      {onRetry && (
        <Button type="button" size="sm" variant="outline" onClick={onRetry} className="gap-1.5">
          <RefreshCw className="h-3.5 w-3.5" /> Try again
        </Button>
      )}
    </div>
  );
}

export function EmptyBlock({
  title = 'Nothing here yet',
  body,
  action,
  icon: Icon = Inbox,
}: {
  title?: string;
  body?: React.ReactNode;
  action?: React.ReactNode;
  icon?: React.ComponentType<{ className?: string }>;
}) {
  return (
    <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-white/15 bg-white/[0.02] px-6 py-10 text-center">
      <Icon className="h-6 w-6 text-white/30" />
      <p className="text-sm font-semibold text-white/80">{title}</p>
      {body && <p className="max-w-md text-xs leading-relaxed text-white/50">{body}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

/** Shown above data that loaded successfully but has not refreshed since the last failure. */
export function StaleBanner({ onRetry }: { onRetry?: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn-500/30 bg-warn-950/40 px-3 py-2 text-[11px] text-warn-200">
      <span className="flex items-center gap-2">
        <CloudOff className="h-3.5 w-3.5" />
        Last updated before the connection dropped.
      </span>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="rounded-md border border-warn-500/40 px-2 py-0.5 font-semibold hover:bg-warn-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
        >
          Refresh
        </button>
      )}
    </div>
  );
}

interface StateBlockProps<T> {
  /** Anything from `useResource`; the four fields are read straight off it. */
  resource: {
    data: T | null;
    error: Error | null;
    isLoading: boolean;
    isStale: boolean;
    isEmpty: boolean;
    refetch: () => void;
  };
  skeletonRows?: number;
  emptyTitle?: string;
  emptyBody?: React.ReactNode;
  emptyAction?: React.ReactNode;
  errorTitle?: string;
  /** Rendered only with data present and no error. */
  children: (data: T) => React.ReactNode;
}

export function StateBlock<T>({
  resource,
  skeletonRows = 3,
  emptyTitle,
  emptyBody,
  emptyAction,
  errorTitle,
  children,
}: StateBlockProps<T>) {
  const { data, error, isLoading, isStale, isEmpty, refetch } = resource;

  if (isLoading && !data) {
    return (
      <div className="space-y-3">
        <SkeletonBlock rows={skeletonRows} />
        <div className="flex items-center gap-2 text-[11px] text-white/40">
          <LoadingSpinner size="sm" /> Loading…
        </div>
      </div>
    );
  }
  if (error && !data) {
    return <ErrorBlock error={error} onRetry={refetch} title={errorTitle} />;
  }
  if (!data) {
    // Neither loading nor failed nor holding data: say so instead of rendering an empty frame.
    return <EmptyBlock title={emptyTitle} body={emptyBody} action={emptyAction} />;
  }
  return (
    <div className="space-y-3">
      {isStale && <StaleBanner onRetry={refetch} />}
      {isEmpty ? (
        <EmptyBlock title={emptyTitle} body={emptyBody} action={emptyAction} />
      ) : (
        children(data)
      )}
    </div>
  );
}
