'use client';

export const dynamic = 'force-dynamic';

import React, { useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth';
import {
  getImpactDetail,
  listImpactEvents,
  reassessImpact,
  resolveImpactEvent,
} from '@/lib/api';
import type { ImpactEvent } from '@/lib/types';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { StateBlock } from '@/components/ui/state-block';
import { useResource } from '@/lib/useResource';
import { useInFlight } from '@/lib/useInFlight';
import { useToast } from '@/components/ui/toast';
import { ApiError } from '@/lib/api';
import { absoluteTime, counted, formatCount, humanLabel, relativeTime } from '@/lib/format';
import { impactSeverityBadge } from '@/lib/colors';
import {
  RotateCw,
  GitBranch,
  ArrowRight,
  ShieldAlert,
  CheckCircle2,
  ExternalLink,
} from 'lucide-react';

export default function ImpactEventsPage() {
  const { currentOrg } = useAuth();
  const { toast } = useToast();
  const [selectedEvent, setSelectedEvent] = useState<any | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  /** One in-flight action per event: a double click would dispatch two reassessments, and each
   *  one spends the model budget on the same stale findings. */
  const [busy, setBusy] = useState<string | null>(null);
  const flight = useInFlight();

  const events = useResource(() => listImpactEvents(), {
    deps: [currentOrg?.id],
    // A REASSESSING event is a job running on the server; the list is the only place that learns
    // when it lands. Once everything is settled, polling stops.
    pollMs: 4000,
    pollWhile: (rows) => rows.some((e) => e.status === 'REASSESSING'),
  });

  const run = async (id: string, action: () => Promise<unknown>, done: string, failed: string) => {
    // `busy` is React state, so two clicks in the same tick both see null and both POST; the flight
    // guard below flips synchronously instead.
    if (!flight.begin(id)) return;
    setBusy(id);
    try {
      await action();
      await events.refetch();
      toast(done, 'success');
    } catch (err) {
      const reason = err instanceof ApiError ? err.message : 'The service did not explain the failure.';
      if (err instanceof ApiError && err.retryAfterSeconds) {
        toast(`${reason} Wait ${err.retryAfterSeconds}s before retrying.`, 'error');
      } else {
        toast(`${failed} ${reason}`, 'error');
      }
    } finally {
      flight.end(id);
      setBusy(null);
    }
  };

  const handleInspect = async (id: string) => {
    setDetailLoading(true);
    try {
      const data = await getImpactDetail(id);
      setSelectedEvent(data);
    } catch (err: any) {
      toast(`Affected content could not be loaded: ${err.message}`, 'error');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleReassess = (id: string) =>
    run(
      id,
      async () => {
        await reassessImpact(id);
        if (selectedEvent?.event?.id === id) setSelectedEvent(null);
      },
      'Reassessment started.',
      'Reassessment could not be started.'
    );

  const handleResolve = (id: string) =>
    run(
      id,
      async () => {
        await resolveImpactEvent(id);
        if (selectedEvent?.event?.id === id) setSelectedEvent(null);
      },
      'Marked resolved. The event stays in the audit trail.',
      'The event could not be closed.'
    );

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-white/10 pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">Change impact</h1>
          <p className="mt-1 text-xs text-white/50">
            Reviews affected by a change to approved knowledge.
          </p>
        </div>

        <Link href="/graph">
          <Button variant="outline" size="sm" className="gap-1.5 text-xs">
            <GitBranch className="h-3.5 w-3.5" />
            Open graph
          </Button>
        </Link>
      </div>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-3 space-y-0 border-b border-white/10 px-4 py-3">
          <CardTitle className="flex items-center gap-2 text-sm font-semibold text-white">
            <ShieldAlert className="h-4 w-4 text-white/50" />
            Events
          </CardTitle>
          {events.data && (
            <span className="text-xs tabular-nums text-white/50">{formatCount(events.data.length)}</span>
          )}
        </CardHeader>
        <CardContent className="px-4 py-3">
          <StateBlock
            resource={events}
            skeletonRows={3}
            errorTitle="Impact events could not be loaded"
            emptyTitle="No events waiting on a knowledge change"
            emptyBody="Nothing reviewed depends on a superseded version of the brand knowledge."
          >
            {(rows) => (
              <div className="divide-y divide-white/10">
                {rows.map((ev) => {
                  const sevBadge = impactSeverityBadge(ev.severity);

                  return (
                    <div
                      key={ev.id}
                      className="flex flex-col gap-3 py-3 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={sevBadge} className="text-[11px]" title={ev.severity}>
                            {humanLabel(ev.severity)}
                          </Badge>
                          <Badge variant="outline" className="font-mono text-[11px] tabular-nums text-white/60">
                            v{ev.from_version} → v{ev.to_version}
                          </Badge>
                          <Badge variant="secondary" className="text-[11px]" title={ev.status}>
                            {humanLabel(ev.status)}
                          </Badge>
                        </div>
                        <p className="text-xs text-white/90">{ev.change_summary}</p>
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-white/45">
                          <span title="Reviews the pipeline re-opened when this rule changed">
                            {counted(ev.affected_count, 'review affected', 'reviews affected')}
                          </span>
                          <span aria-hidden="true">·</span>
                          <span title={absoluteTime(ev.created_at)}>{relativeTime(ev.created_at)}</span>
                          {ev.status === 'REASSESSING' && (
                            <span className="flex items-center gap-1 text-warn-300">
                              <RotateCw className="h-3 w-3 animate-spin" /> re-reviews running
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => handleInspect(ev.id)}
                          className="text-xs"
                        >
                          Inspect
                        </Button>
                        {ev.status !== 'RESOLVED' && (
                          <>
                            <Button
                              size="sm"
                              onClick={() => handleReassess(ev.id)}
                              isLoading={busy === ev.id}
                              disabled={!!busy && busy !== ev.id}
                              className="gap-1.5 text-xs"
                            >
                              <RotateCw className="h-3.5 w-3.5" />
                              Reassess
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => handleResolve(ev.id)}
                              disabled={!!busy}
                              className="gap-1.5 text-xs"
                              title="Close this event once its reassessments have been read."
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" />
                              Mark resolved
                            </Button>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </StateBlock>
        </CardContent>
      </Card>

      {/* Inspect Impact Detail Dialog */}
      <Dialog
        open={!!selectedEvent}
        onClose={() => setSelectedEvent(null)}
        title="Affected content"
        description="Every version and review reached from this change."
      >
        {selectedEvent && (
          <div className="space-y-4 pt-2 text-xs">
            <div className="space-y-1 rounded-lg border border-white/10 bg-white/[0.03] p-3">
              <div className="flex items-center justify-between gap-3">
                <span className="text-[11px] font-semibold text-white/60">Change rationale</span>
                <Badge variant="outline" className="font-mono text-[11px] tabular-nums text-white/60">
                  v{selectedEvent.event.from_version} → v{selectedEvent.event.to_version}
                </Badge>
              </div>
              <p className="font-medium text-white">{selectedEvent.event.change_summary}</p>
            </div>

            <div>
              <h5 className="mb-2 text-xs font-semibold text-white">
                Affected items{' '}
                <span className="tabular-nums text-white/50">{formatCount(selectedEvent.affected?.length || 0)}</span>
              </h5>
              {selectedEvent.affected && selectedEvent.affected.length > 0 ? (
                <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1 scrollbar-thin">
                  {selectedEvent.affected.map((aff: any) => (
                    <div
                      key={aff.id}
                      className="flex items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2"
                    >
                      <div className="min-w-0">
                        <Badge variant="secondary" className="mb-1 text-[11px]" title={aff.entity_type}>
                          {humanLabel(aff.entity_type)} · depth{' '}
                          <span className="tabular-nums">{aff.depth}</span>
                        </Badge>
                        <p className="truncate font-semibold text-white">{aff.label}</p>
                      </div>
                      {aff.ref_id && aff.entity_type === 'REVIEW' && (
                        <Link href={`/reviews/${aff.ref_id}`}>
                          <Button size="sm" variant="outline" className="h-6 gap-1 text-[11px]">
                            Review <ExternalLink className="h-3 w-3" />
                          </Button>
                        </Link>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-white/50">Nothing depends on this item.</p>
              )}
            </div>

            <div className="flex justify-end gap-2 border-t border-white/10 pt-3">
              <Button variant="outline" onClick={() => setSelectedEvent(null)}>
                Close
              </Button>
              {selectedEvent.event.status !== 'RESOLVED' && (
                <>
                  <Button
                    variant="outline"
                    onClick={() => handleResolve(selectedEvent.event.id)}
                    disabled={!!busy}
                    className="gap-1.5"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Mark resolved
                  </Button>
                  <Button
                    onClick={() => handleReassess(selectedEvent.event.id)}
                    isLoading={busy === selectedEvent.event.id}
                    disabled={!!busy && busy !== selectedEvent.event.id}
                  >
                    Reassess
                  </Button>
                </>
              )}
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
