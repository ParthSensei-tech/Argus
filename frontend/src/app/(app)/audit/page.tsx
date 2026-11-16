'use client';

export const dynamic = 'force-dynamic';

import React, { useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth';
import { getAuditLog, verifyAuditChain } from '@/lib/api';
import type { AuditEvent, ChainVerification } from '@/lib/types';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { StateBlock } from '@/components/ui/state-block';
import { useResource } from '@/lib/useResource';
import { absoluteTime, counted, formatCount, humanLabel, relativeTime } from '@/lib/format';
import { ChevronDown, ChevronRight, History, ShieldAlert, ShieldCheck, Unlock } from 'lucide-react';

/**
 * The chain claim is a computation, not a caption: this is the result of `/api/v1/audit/verify` or an
 * explicit "not verified" — never a hardcoded badge.
 */
function ChainBadge({ resource }: { resource: ReturnType<typeof useResource<ChainVerification>> }) {
  const { data, error, isLoading, refetch } = resource;

  if (error && !data) {
    const adminOnly = error instanceof Object && 'status' in error && (error as { status: number }).status === 403;
    return (
      <button
        type="button"
        onClick={refetch}
        aria-label="Retry the hash chain check"
        className="flex items-center gap-1 rounded-md border border-white/15 bg-white/[0.04] px-2.5 py-1 text-[11px] font-semibold text-white/70 hover:bg-white/[0.08] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
      >
        <Unlock className="h-3.5 w-3.5" />
        {adminOnly ? 'Chain check is admin-only' : 'Chain not verified — try again'}
      </button>
    );
  }
  if (isLoading && !data) {
    return (
      <Badge variant="outline" className="gap-1 py-1 text-xs text-white/60">
        <History className="h-3.5 w-3.5 animate-spin" /> Checking chain…
      </Badge>
    );
  }
  if (!data) {
    return (
      <Badge variant="outline" className="gap-1 py-1 text-xs text-white/60">
        <Unlock className="h-3.5 w-3.5" /> Chain not verified
      </Badge>
    );
  }
  if (data.valid && data.forks.length === 0) {
    return (
      <Badge variant="success" className="gap-1 py-1 text-xs" title="GET /api/v1/audit/verify">
        <ShieldCheck className="h-3.5 w-3.5" />
        {data.checked === 0
          ? 'Nothing to verify — no events recorded'
          : `Chain verified (${formatCount(data.checked)}/${formatCount(data.total)} events)`}
      </Badge>
    );
  }
  // "5 branches" is not a finding a reviewer can act on. Say the check failed, say how much of the
  // ledger is affected, and only name an event id when the walk reached one.
  const outside = Math.max(data.total - data.checked, data.forks.length);
  const brokenAt = typeof data.broken_at === 'string' && /^[0-9a-f]{8}-/i.test(data.broken_at)
    ? data.broken_at.slice(0, 8)
    : null;
  return (
    <button
      type="button"
      onClick={refetch}
      aria-label="Retry the hash chain check"
      title={brokenAt
        ? `The recomputed digest first disagrees at event ${brokenAt}`
        : `${counted(outside, 'event')} cannot be reached by following the chain from its first entry`}
      className="flex items-center gap-1 rounded-md border border-red-500/40 bg-red-950/50 px-2.5 py-1 text-[11px] font-bold text-red-200 hover:bg-red-950/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
    >
      <ShieldAlert className="h-3.5 w-3.5" />
      {brokenAt
        ? `Chain check failed at ${brokenAt} — ${formatCount(data.checked)}/${formatCount(data.total)} verified`
        : `Chain check failed — ${counted(outside, 'event')} outside the chain (${formatCount(data.checked)}/${formatCount(data.total)})`}
    </button>
  );
}

export default function AuditTrailPage() {
  const { currentOrg, memberships } = useAuth();
  const isAdmin = memberships.find((m) => m.org_id === currentOrg?.id)?.role === 'ADMIN';
  // A ledger is 100 rows deep; the payload is only interesting once you have chosen a row, so it
  // stays a count until asked for rather than printing raw JSON on every line.
  const [openEvent, setOpenEvent] = useState<string | null>(null);

  const logs = useResource(() => getAuditLog({ limit: 100 }), {
    deps: [currentOrg?.id],
    isEmpty: (data) => data.length === 0,
  });
  // Only an admin can ask the server to recompute the chain, so the request is not even made for
  // anybody else — the badge says "admin-only" instead of failing at them.
  const verification = useResource(
    () => (isAdmin ? verifyAuditChain() : Promise.resolve(null as unknown as ChainVerification)),
    { deps: [isAdmin] }
  );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-white/10 pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">Audit trail</h1>
          <p className="mt-1 text-xs text-white/50">
            Every decision and revision, in one hash-chained ledger.
          </p>
        </div>

        {isAdmin ? (
          <ChainBadge resource={verification} />
        ) : (
          <Badge variant="outline" className="gap-1 py-1 text-xs text-white/60">
            <Unlock className="h-3.5 w-3.5" /> Verification is admin-only
          </Badge>
        )}
      </div>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-3 space-y-0 border-b border-white/10 px-4 py-3">
          <CardTitle className="flex items-center gap-2 text-sm font-semibold text-white">
            <History className="h-4 w-4 text-white/50" />
            Events
          </CardTitle>
          {logs.data && (
            <span className="text-xs tabular-nums text-white/50">{formatCount(logs.data.length)}</span>
          )}
        </CardHeader>
        <CardContent className="p-0">
          <StateBlock
            resource={logs}
            skeletonRows={4}
            errorTitle="The audit trail could not be loaded"
            emptyTitle="No audit events yet"
            emptyBody={
              <>
                Nothing has been decided yet.{' '}
                <Link href="/reviews/new" className="text-sakura-300 underline">
                  Submit content
                </Link>{' '}
                or approve a rule to write the first entry.
              </>
            }
          >
            {(rows) => (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-white/10 bg-white/[0.03] text-[11px] font-semibold text-white/50">
                    <tr>
                      <th className="px-4 py-2 font-semibold">When</th>
                      <th className="px-4 py-2 font-semibold">Action</th>
                      <th className="px-4 py-2 font-semibold">Entity</th>
                      <th className="px-4 py-2 font-semibold">ID</th>
                      <th className="px-4 py-2 font-semibold">Payload</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.07]">
                    {rows.map((log: AuditEvent) => (
                      <tr key={log.id} className="hover:bg-white/[0.03]">
                        <td className="whitespace-nowrap px-4 py-2 text-[11px] text-white/55">
                          <span title={absoluteTime(log.created_at)}>{relativeTime(log.created_at)}</span>
                          <span className="block truncate font-mono text-[11px] text-white/35" title={log.hash}>
                            {log.hash ? log.hash.slice(0, 12) : '—'}
                          </span>
                        </td>
                        <td className="px-4 py-2">
                          <span className="text-[11px] font-medium text-white/85" title={log.action}>
                            {humanLabel(log.action)}
                          </span>
                          <span className="mt-0.5 block truncate text-[11px] text-white/45">{log.actor}</span>
                        </td>
                        <td className="px-4 py-2 text-[11px] text-white/70" title={log.entity_type}>{humanLabel(log.entity_type)}</td>
                        <td className="px-4 py-2 font-mono text-[11px] text-white/45">
                          <span title={log.entity_id || undefined}>
                            {log.entity_id ? log.entity_id.slice(0, 12) + '…' : '—'}
                          </span>
                        </td>
                        <td className="px-4 py-2">
                          <button
                            type="button"
                            onClick={() => setOpenEvent(openEvent === log.id ? null : log.id)}
                            aria-expanded={openEvent === log.id}
                            className="flex items-center gap-1.5 text-[11px] text-white/55 hover:text-white/85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
                          >
                            {openEvent === log.id
                              ? <ChevronDown className="h-3 w-3 shrink-0" />
                              : <ChevronRight className="h-3 w-3 shrink-0" />}
                            {counted(Object.keys(log.payload ?? {}).length, 'field')}
                          </button>
                          {openEvent === log.id && (
                            <dl className="mt-1.5 max-w-md space-y-1 rounded-md border border-white/10 bg-black/30 p-2.5">
                              {Object.entries(log.payload ?? {}).map(([key, value]) => (
                                <div key={key} className="flex gap-2 text-[11px]">
                                  <dt className="w-32 shrink-0 text-white/40" title={key}>{humanLabel(key)}</dt>
                                  <dd className="min-w-0 flex-1 break-words font-mono text-white/65">
                                    {typeof value === 'object' && value !== null
                                      ? JSON.stringify(value)
                                      : String(value)}
                                  </dd>
                                </div>
                              ))}
                              {Object.keys(log.payload ?? {}).length === 0 && (
                                <dd className="text-[11px] text-white/35">Nothing was recorded beside this event.</dd>
                              )}
                            </dl>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </StateBlock>
        </CardContent>
        {logs.data && logs.data.length > 0 && (
          <div className="flex items-center justify-between gap-3 border-t border-white/10 px-4 py-2.5">
            <p className="text-[11px] text-white/45">
              Last <span className="tabular-nums">{formatCount(logs.data.length)}</span> events; the chain check covers all of them.
            </p>
            <Button size="sm" variant="outline" className="gap-1.5 text-xs" onClick={logs.refetch}>
              <History className="h-3.5 w-3.5" /> Refresh
            </Button>
          </div>
        )}
      </Card>
    </div>
  );
}
