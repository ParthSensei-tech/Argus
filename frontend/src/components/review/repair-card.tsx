'use client';

import React, { useState } from 'react';
import { ApiError, getRepair, startRepair } from '@/lib/api';
import { useInFlight } from '@/lib/useInFlight';
import type { RepairChange, RepairResult } from '@/lib/types';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { humanLabel, isModelName } from '@/lib/format';
import { Alert } from '@/components/ui/alert';
import { ErrorBlock, StaleBanner } from '@/components/ui/state-block';
import { useResource } from '@/lib/useResource';
import { useToast } from '@/components/ui/toast';
import {
  Scale,
  ShieldAlert,
  ShieldCheck,
  Wand2,
  GitCompareArrows,
  CheckCircle2,
  XCircle,
  ListChecks,
  Cpu,
} from 'lucide-react';

const ACTIVE_STATUSES = ['QUEUED', 'RUNNING'];

const STATUS_BADGE: Record<string, 'success' | 'destructive' | 'warning' | 'secondary'> = {
  REPAIRABLE: 'success',
  NOT_REQUIRED: 'secondary',
  NO_FEASIBLE_REPAIR: 'destructive',
  VERIFICATION_FAILED: 'destructive',
  FAILED: 'destructive',
  QUEUED: 'warning',
  RUNNING: 'warning',
};

function DiffView({ repair }: { repair: RepairResult }) {
  if (!repair.diff.length) return null;
  return (
    <div>
      <p className="mb-1.5 text-[11px] font-medium text-purple-300/70">Changes</p>
      <p className="whitespace-pre-wrap rounded-xl border border-purple-900/50 bg-purple-950/60 p-3 font-mono text-[11px] leading-relaxed text-purple-100">
        {repair.diff.map((h, i) => {
          if (h.op === 'equal') return <span key={i}>{h.text} </span>;
          return (
            <span key={i}>
              {h.original ? (
                <span className="rounded bg-red-500/20 px-1 text-red-300 line-through">{h.original}</span>
              ) : null}{' '}
              {h.repaired ? (
                <span className="rounded bg-emerald-500/20 px-1 font-semibold text-emerald-300">{h.repaired}</span>
              ) : null}{' '}
            </span>
          );
        })}
      </p>
    </div>
  );
}

function ChangeRow({ change, repair }: { change: RepairChange; repair: RepairResult }) {
  const constraints = repair.constraints.filter((c) => change.constraint_ids.includes(c.id));
  return (
    <div className="rounded-xl border border-purple-800/60 bg-purple-950/40 p-3 text-xs space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold text-purple-200">
          {change.segment_index === -1 ? 'Document level' : `Segment ${change.segment_index + 1}`}
          <span className="ml-2 font-normal text-purple-300/60" title={change.option_source}>from {humanLabel(change.option_source)}</span>
        </span>
        {change.costs?.total !== undefined && (
          <span className="text-[11px] font-mono text-amber-300/80 tabular-nums">cost {change.costs.total}</span>
        )}
      </div>
      {change.original && (
        <p className="font-mono text-[11px] text-red-300/80 line-through">{change.original}</p>
      )}
      <p className="font-mono text-[11px] font-semibold text-emerald-300">{change.replaced_with}</p>

      {constraints.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {constraints.map((c) => (
            <span
              key={c.id}
              title={c.explanation}
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[11px] font-bold text-amber-300"
            >
              {c.id} · {humanLabel(c.kind)}
              {c.source_knowledge?.title ? ` · ${c.source_knowledge.title}` : ''}
            </span>
          ))}
        </div>
      )}
      {change.violations_addressed.map((v, i) => (
        <p key={i} className="text-[11px] text-purple-200/80">
          <ShieldAlert className="mr-1 inline h-3 w-3 text-amber-400" />
          {v}
        </p>
      ))}
      {change.rationale && (
        <p className="text-[11px] text-purple-300/70">
          {change.rationale}
          {change.why_preferred
            ? ` — chosen because ${change.why_preferred.charAt(0).toLowerCase()}${change.why_preferred.slice(1)}`
            : ''}
        </p>
      )}
    </div>
  );
}

export function RepairCard({
  reviewId,
  reviewStatus,
  onApply,
}: {
  reviewId: string;
  reviewStatus: string;
  onApply: (repairedText: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showSolver, setShowSolver] = useState(false);
  const flight = useInFlight();
  const { toast } = useToast();

  const repairResource = useResource<RepairResult | null>(
    () =>
      getRepair(reviewId).catch((err) => {
        // The API answers 404 for "nobody has run a repair here", which is a fact about the review
        // and not a failure of this card. Anything else stays an error so it cannot be mistaken for
        // the same thing.
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }),
    {
      deps: [reviewId],
      pollMs: 2500,
      // A QUEUED or RUNNING repair is a job on the server; a settled one is not worth re-asking.
      pollWhile: (r) => !!r && ACTIVE_STATUSES.includes(r.status),
    }
  );
  const repair = repairResource.data;

  const generate = async () => {
    // A repair dispatches a pipeline that can spend model requests, so a double click is not a
    // harmless double refresh — the second one supersedes the first.
    if (!flight.begin('repair')) return;
    setBusy(true);
    setError(null);
    try {
      await startRepair(reviewId);
      repairResource.refetch();
      toast('Repair started — solving against the constraints and re-verifying.', 'success');
    } catch (err) {
      const reason = err instanceof ApiError ? err.message : 'The repair could not be started.';
      setError(reason);
      toast(reason, 'error');
    } finally {
      flight.end('repair');
      setBusy(false);
    }
  };

  const canGenerate = ['AWAITING_REVIEW', 'COMPLETED'].includes(reviewStatus);
  const hard = repair?.verification.hard ?? [];
  const hardFailed = hard.filter((c) => !c.passed);
  const soft = repair?.constraints.filter((c) => c.category === 'SOFT') ?? [];
  const selectedSegments = (repair?.segments ?? []).filter((s) => s.options.length > 0);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-start justify-between gap-2">
          <div>
            <CardTitle className="text-sm font-semibold flex items-center gap-2 text-white">
              <Scale className="h-4 w-4 text-amber-400" />
              Minimal repair
            </CardTitle>
            <CardDescription className="text-xs text-purple-200/70">
              The smallest edit that satisfies every hard brand rule, solved with CP-SAT and re-verified before you apply it.
            </CardDescription>
          </div>
          {canGenerate && (
            <Button size="sm" onClick={generate} isLoading={busy} className="h-7 text-[11px] shrink-0">
              {repair ? 'Re-run repair' : 'Generate repair'}
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3.5">
        {error && <Alert variant="destructive" title="Repair failed">{error}</Alert>}

        {repairResource.error && (
          <ErrorBlock
            error={repairResource.error}
            onRetry={repairResource.refetch}
            title="This review's repair history could not be read"
          />
        )}
        {repairResource.isStale && <StaleBanner onRetry={repairResource.refetch} />}

        {!repair && !busy && !repairResource.error && !repairResource.isLoading && (
          <p className="py-2 text-center text-xs text-purple-300/60">
            No repair has been run on this review.
          </p>
        )}

        {repair && (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={STATUS_BADGE[repair.status] ?? 'secondary'}>{humanLabel(repair.status)}</Badge>
              {repair.verification.verified_compliant ? (
                <Badge variant="success" className="gap-1" title="Every hard constraint passed and the meaning was re-checked">
                  <ShieldCheck className="h-3 w-3" /> hard rules and meaning verified
                </Badge>
              ) : (
                <Badge variant="warning" title="The repair did not clear verification — a human must review it">needs a human</Badge>
              )}
              <span className="text-[11px] text-purple-300/60" title={`Candidate drafts came from ${repair.model || 'the stage rules'}.`}>
                {isModelName(repair.model) ? `model: ${repair.model}` : 'drafts from the stage rules'} · solver:{' '}
                {repair.solver.solver || '—'}
              </span>
            </div>

            {ACTIVE_STATUSES.includes(repair.status) && (
              <p className="animate-pulse text-xs text-amber-300/80">
                Running: split the copy → build constraints → draft candidates → solve → verify.
              </p>
            )}

            {repair.status === 'NOT_REQUIRED' && (
              <p className="text-xs text-purple-200/80">
                No hard constraint applies — the content needs no repair.
              </p>
            )}

            {(repair.status === 'NO_FEASIBLE_REPAIR' || repair.status === 'FAILED') && (
              <Alert variant="destructive" title="No feasible repair">
                <p className="text-xs">{repair.failure_reason || repair.error}</p>
                <p className="mt-1 text-[11px] text-purple-200/70">
                  The engine returns nothing rather than an invalid correction — provide wording
                  guidance, adjust approved knowledge, or edit manually.
                </p>
              </Alert>
            )}

            {repair.status === 'VERIFICATION_FAILED' && (
              <Alert variant="destructive" title="Repair failed verification">
                <p className="text-xs">{repair.failure_reason}</p>
                {hardFailed.length > 0 && (
                  <ul className="mt-1 list-disc pl-4 text-[11px]">
                    {hardFailed.map((c) => (
                      <li key={c.constraint_id}>{c.constraint_id} ({humanLabel(c.kind)}): {c.detail}</li>
                    ))}
                  </ul>
                )}
                {repair.verification.semantic?.ran && repair.verification.semantic.passed === false && (
                  <p className="mt-1 text-[11px]">Semantic verification: {(repair.verification.semantic.reasons || []).join('; ')}</p>
                )}
              </Alert>
            )}

            {(repair.status === 'REPAIRABLE' || repair.status === 'VERIFICATION_FAILED') && repair.diff.length > 0 && (
              <>
                <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                  <div>
                    <p className="mb-1.5 text-[11px] font-bold text-red-400">Original</p>
                    <div className="whitespace-pre-wrap rounded-xl border border-red-500/30 bg-red-950/20 p-3 font-mono text-[11px] text-purple-100">
                      {repair.original_text}
                    </div>
                  </div>
                  <div>
                    <p className="mb-1.5 text-[11px] font-bold text-emerald-400">Repaired</p>
                    <div className="whitespace-pre-wrap rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-3 font-mono text-[11px] text-purple-100">
                      {repair.repaired_text}
                    </div>
                  </div>
                </div>
                <DiffView repair={repair} />
              </>
            )}

            {repair.explanation.length > 0 && (
              <div className="space-y-2.5">
                <p className="text-[11px] font-semibold text-purple-300/70 flex items-center gap-1.5">
                  <GitCompareArrows className="h-3.5 w-3.5" /> Changes and why they were preferred
                </p>
                {repair.explanation.map((ch, i) => (
                  <ChangeRow key={i} change={ch} repair={repair} />
                ))}
              </div>
            )}

            {hard.length > 0 && (
              <div>
                <p className="mb-1.5 text-[11px] font-semibold text-purple-300/70 flex items-center gap-1.5">
                  <ListChecks className="h-3.5 w-3.5" /> Hard constraint re-verification
                </p>
                <div className="space-y-1">
                  {hard.map((c) => (
                    <p key={c.constraint_id} className="flex items-start gap-1.5 text-[11px]">
                      {c.passed ? (
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
                      ) : (
                        <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-red-400" />
                      )}
                      <span className="text-purple-200/80">
                        <strong>{c.constraint_id}</strong> {humanLabel(c.kind)}: {c.detail}
                        {c.policy ? <span className="text-purple-300/60"> — policy: {c.policy}</span> : null}
                      </span>
                    </p>
                  ))}
                </div>
                {soft.length > 0 && (
                  <p className="mt-1.5 text-[11px] text-purple-300/60">
                    Soft goals weighed: {soft.map((s) => `${humanLabel(s.kind)} (weight ${s.priority})`).join(', ')}
                  </p>
                )}
              </div>
            )}

            {selectedSegments.length > 0 && (
              <div>
                <button
                  onClick={() => setShowSolver((v) => !v)}
                  className="flex items-center gap-1.5 text-[11px] font-semibold text-purple-300/70 hover:text-amber-300"
                >
                  <Cpu className="h-3.5 w-3.5" />
                  Candidate comparison ({humanLabel(repair.solver.status)}
                  {repair.solver.objective !== undefined ? `, objective ${repair.solver.objective}` : ''})
                </button>
                {showSolver && (
                  <div className="mt-2 space-y-2">
                    {selectedSegments.map((s) => (
                      <div key={s.index} className="rounded-xl border border-purple-900/50 bg-purple-950/30 p-2.5 text-[11px]">
                        <p className="font-semibold text-purple-200">Segment {s.index + 1}{s.is_cta ? ' (CTA)' : ''}</p>
                        {s.options.map((o, j) => (
                          <p
                            key={j}
                            className={`mt-1 font-mono ${s.selected === j ? 'text-amber-300' : 'text-purple-300/60'}`}
                          >
                            {s.selected === j ? '▶ ' : '   '}
                            [{humanLabel(o.source)}{o.hard_ok ? '' : ' · infeasible'}]{' '}
                            {o.text === '' ? '(delete segment)' : o.text.length > 80 ? `${o.text.slice(0, 80)}…` : o.text}{' '}
                            — cost {o.cost_total}
                          </p>
                        ))}
                      </div>
                    ))}
                    {repair.solver.reason && (
                      <p className="text-[11px] text-red-300/80">{repair.solver.reason}</p>
                    )}
                  </div>
                )}
              </div>
            )}

            {repair.unresolved.length > 0 && (
              <Alert variant="warning" title="Unresolved issues">
                <ul className="list-disc space-y-0.5 pl-4 text-[11px]">
                  {repair.unresolved.map((u, i) => (
                    <li key={i}>{u}</li>
                  ))}
                </ul>
              </Alert>
            )}

            {repair.status === 'REPAIRABLE' && repair.repaired_text && (
              <div className="flex items-center justify-between border-t border-purple-900/40 pt-3">
                <p className="text-[11px] text-purple-300/70">
                  {repair.verification.verified_compliant
                    ? 'Correction verified against all hard constraints and semantically re-checked.'
                    : 'Correction passed deterministic checks; apply it and re-run the review for full re-verification.'}
                </p>
                <Button size="sm" className="h-7 shrink-0 text-[11px]" onClick={() => onApply(repair.repaired_text)}>
                  <Wand2 className="mr-1 h-3 w-3" /> Apply & Re-verify
                </Button>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
