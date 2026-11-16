'use client';

import React, { useEffect, useMemo, useState } from 'react';
import { getFindingTrace } from '@/lib/api';
import type { FindingTrace, TraceAssumption } from '@/lib/types';
import { Badge } from '@/components/ui/badge';
import { absoluteTime, assumptionKindLabel, counted, humanLabel, knowledgeTypeLabel, parseTimestamp, relativeTime } from '@/lib/format';
import { ErrorBlock, SkeletonBlock } from '@/components/ui/state-block';
import {
  CheckCircle2,
  Clock,
  GitBranch,
  Layers,
  ScrollText,
  ShieldAlert,
  ShieldQuestion,
  XCircle,
} from 'lucide-react';

function locationText(loc: Record<string, unknown>): string {
  const parts = Object.entries(loc || {})
    .filter(([, v]) => v !== null && v !== undefined && v !== '')
    .map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : String(v)}`);
  return parts.join(' · ');
}

export function TracePanel({ reviewId, findingId }: { reviewId: string; findingId: string }) {
  const [trace, setTrace] = useState<FindingTrace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<'proof' | 'citations' | 'lineage'>('proof');
  const [asOf, setAsOf] = useState('');

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    const asOfDate = asOf ? parseTimestamp(asOf) : null;
    const iso = asOfDate ? asOfDate.toISOString() : undefined;
    getFindingTrace(reviewId, findingId, iso)
      .then((t) => active && setTrace(t))
      .catch((e) => active && setError(e.message || 'Failed to load trace'))
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [reviewId, findingId, asOf]);

  const assumptionMap = useMemo(() => {
    const m: Record<string, TraceAssumption> = {};
    (trace?.assumptions || []).forEach((a) => (m[a.id] = a));
    return m;
  }, [trace]);

  if (loading) {
    return <SkeletonBlock rows={2} />;
  }
  if (error || !trace) {
    return (
      <ErrorBlock
        error={new Error(`${error ?? 'Trace unavailable.'} Close and reopen this panel to retry.`)}
        title="Proof trace could not be loaded"
      />
    );
  }

  return (
    <div className="space-y-3 rounded-xl border border-amber-500/25 bg-purple-950/50 p-4">
      {/* Verdict + point-in-time control */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-purple-800/40 pb-3">
        <div className="flex items-center gap-2">
          {trace.conclusion_holds ? (
            <Badge variant="success" className="gap-1">
              <CheckCircle2 className="h-3 w-3" /> Conclusion holds
            </Badge>
          ) : (
            <Badge variant={trace.derived_status_at_as_of === 'STALE' ? 'warning' : 'destructive'} className="gap-1">
              <ShieldAlert className="h-3 w-3" /> {humanLabel(trace.derived_status_at_as_of)}
            </Badge>
          )}
          {trace.as_of && (
            <span className="text-[11px] text-purple-300/70">
              as of <code className="font-mono text-amber-300">{absoluteTime(trace.as_of)}</code>
            </span>
          )}
        </div>
        <label className="flex items-center gap-1.5 text-[11px] text-purple-300/80">
          <Clock className="h-3 w-3" /> View as of
          <input
            type="datetime-local"
            value={asOf}
            onChange={(e) => setAsOf(e.target.value)}
            className="rounded-md border border-purple-700/60 bg-purple-950/60 px-1.5 py-0.5 text-[11px] text-white [color-scheme:dark]"
          />
          {asOf && (
            <button
              onClick={() => setAsOf('')}
              aria-label="Reset to present"
              className="text-purple-400 hover:text-white"
              title="Reset to present"
            >
              <XCircle className="h-3 w-3" />
            </button>
          )}
        </label>
      </div>

      {/* Tabs */}
      <div className="flex gap-1.5">
        {(
          [
            ['proof', 'Proof tree', ShieldQuestion],
            ['citations', `Citations (${trace.citations.length})`, Layers],
            ['lineage', 'Rule lineage', ScrollText],
          ] as const
        ).map(([key, label, Icon]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={[
              'flex items-center gap-1 rounded-lg border px-2 py-1 text-[11px] font-semibold transition',
              tab === key
                ? 'border-amber-400/70 bg-amber-500/15 text-white'
                : 'border-purple-800/60 bg-purple-950/40 text-purple-300 hover:bg-purple-900/50',
            ].join(' ')}
          >
            <Icon className="h-3 w-3" /> {label}
          </button>
        ))}
      </div>

      {tab === 'proof' && (
        <div className="space-y-2.5">
          {trace.justification_tree.length === 0 && (
            <p className="text-[11px] text-purple-300/60">
              This conclusion has no recorded assumptions or grounds.
            </p>
          )}
          {trace.justification_tree.map((tree, ti) => (
            <div key={tree.justification_id} className="space-y-2">
              {tree.products.map((prod, pi) => (
                <div
                  key={pi}
                  className={[
                    'rounded-lg border p-2.5',
                    prod.holds
                      ? 'border-emerald-500/40 bg-emerald-950/20'
                      : 'border-red-500/40 bg-red-950/20',
                  ].join(' ')}
                >
                  <div className="mb-1.5 flex items-center gap-2 text-[11px] font-semibold">
                    {prod.holds ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5 text-red-400" />
                    )}
                    <span className={prod.holds ? 'text-emerald-300' : 'text-red-300'}>
                      Ground {ti + 1}.{pi + 1} {prod.holds
                        ? 'satisfied'
                        : `defeated — ${counted(prod.missing_assumption_ids.length, 'premise')} withdrawn`}
                    </span>
                  </div>
                  <ul className="space-y-1.5">
                    {prod.all_of.map((ref) => {
                      const a = assumptionMap[ref.id];
                      if (!a) return null;
                      return (
                        <li key={ref.id} className="flex items-start gap-2 text-[11px]">
                          <Badge
                            variant={a.status === 'ACTIVE' ? 'success' : 'destructive'}
                            className="shrink-0 text-[11px] px-1 py-0 mt-0.5"
                          >
                            {humanLabel(a.status)}
                          </Badge>
                          <div>
                            <span className="text-purple-200">{a.statement}</span>
                            <span className="ml-1.5 rounded bg-purple-900/50 px-1 text-[11px] text-purple-300/80" title={a.kind}>
                              {assumptionKindLabel(a.kind)}
                            </span>
                            {a.withdrawal_reason && (
                              <p className="mt-0.5 text-[11px] italic text-red-300/80">
                                Withdrawn: {a.withdrawal_reason}
                              </p>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </div>
          ))}
          {trace.produced_by && (
            <p className="text-[11px] text-purple-300/70">
              Derived by <strong className="text-white">Agent {trace.produced_by.agent_id}</strong> ·{' '}
              {trace.produced_by.name.replace(/^Agent \d+: /, '')} · model <code className="font-mono text-amber-300">{trace.produced_by.model || 'deterministic'}</code>{' '}
              · prompt v{trace.produced_by.prompt_version}
            </p>
          )}
        </div>
      )}

      {tab === 'citations' && (
        <div className="space-y-2">
          {trace.citations.length === 0 && (
            <p className="text-[11px] text-purple-300/60">
              No approved knowledge cited — this rests on agent judgment alone.
            </p>
          )}
          {trace.citations.map((c, i) => (
            <div key={c.evidence_id} className="rounded-lg border border-purple-800/50 bg-purple-950/40 p-2.5 text-[11px] space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-md bg-amber-500/20 px-1.5 py-0.5 font-mono text-[11px] font-bold text-amber-300">
                  [{i + 1}]
                </span>
                <span className="font-semibold text-white">{c.title}</span>
                <Badge variant="outline" className="text-[11px] px-1 py-0 border-purple-600/60" title={c.type}>{knowledgeTypeLabel(c.type)}</Badge>
                <span className="font-mono text-[11px] text-amber-400">
                  cited v{c.pinned_version}
                  {c.superseded && <span className="text-red-400"> → current v{c.current_version}, superseded</span>}
                </span>
                <Badge variant={c.relation === 'CONTRADICTS' ? 'destructive' : 'success'} className="ml-auto text-[11px] px-1 py-0" title={c.relation}>
                  {humanLabel(c.relation)}
                </Badge>
              </div>
              <p className="font-serif italic text-purple-200/90 bg-purple-900/30 rounded-md border border-purple-800/40 p-1.5">
                &ldquo;{c.excerpt}&rdquo;
              </p>
              {locationText(c.source_location) && (
                <p className="font-mono text-[11px] text-purple-300/70">@ {locationText(c.source_location)}</p>
              )}
            </div>
          ))}
        </div>
      )}

      {tab === 'lineage' && (
        <div className="space-y-2.5">
          {trace.rule_history.map((rh) => (
            <div key={rh.knowledge_item_id} className="rounded-lg border border-purple-800/50 bg-purple-950/40 p-2.5">
              <p className="mb-1.5 text-[11px] font-semibold text-white">{rh.title}</p>
              <ol className="space-y-1">
                {rh.versions.map((v) => (
                  <li key={v.version} className="flex items-center gap-2 text-[11px]">
                    <span
                      className={[
                        'rounded px-1.5 py-0.5 font-mono font-bold',
                        v.cited ? 'bg-amber-500/25 text-amber-300' : 'bg-purple-900/50 text-purple-300/70',
                      ].join(' ')}
                    >
                      v{v.version}
                    </span>
                    {v.cited && <span className="text-[11px] font-semibold text-amber-400">cited by this finding</span>}
                    {v.superseded && !v.cited && <span className="text-[11px] text-purple-400">superseded</span>}
                    <span className="italic text-purple-300/80">{v.change_note}</span>
                    {v.created_at && (
                      <span className="ml-auto font-mono text-[11px] text-purple-400/70" title={absoluteTime(v.created_at)}>
                        {relativeTime(v.created_at)}
                      </span>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          ))}
          {trace.rule_history.length === 0 && (
            <p className="text-[11px] text-purple-300/60">No cited rules with version lineage.</p>
          )}
        </div>
      )}

      {/* Graph path */}
      {trace.graph_path.nodes.length > 0 && (
        <div className="border-t border-purple-800/40 pt-2">
          <p className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold text-purple-300/70">
            <GitBranch className="h-3 w-3 text-amber-400" /> Graph path
          </p>
          <div className="flex flex-wrap gap-1.5">
            {trace.graph_path.edges.slice(0, 6).map((e, i) => (
              <span key={i} className="rounded-md border border-purple-700/50 bg-purple-900/40 px-1.5 py-0.5 font-mono text-[11px] text-purple-200">
                {trace.graph_path.nodes.find((n) => n.id === e.src)?.label.slice(0, 22) ?? '?'}{' '}
                <span className="text-amber-300">—{e.relation}→</span>{' '}
                {trace.graph_path.nodes.find((n) => n.id === e.dst)?.label.slice(0, 22) ?? '?'}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
