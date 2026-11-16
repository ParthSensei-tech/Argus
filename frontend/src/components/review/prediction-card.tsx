'use client';

import { useState } from 'react';
import { listReviewPredictions, resolveAbstention, ApiError } from '@/lib/api';
import type { Prediction, ReviewFinding } from '@/lib/types';
import { humanAgreementBadge, outcomeBadge } from '@/lib/colors';
import { absoluteTime, humanLabel, relativeTime } from '@/lib/format';
import { useInFlight } from '@/lib/useInFlight';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Textarea } from '@/components/ui/textarea';
import { StateBlock } from '@/components/ui/state-block';
import { useResource } from '@/lib/useResource';
import { useToast } from '@/components/ui/toast';
import {
  AlertTriangle,
  Check,
  CircleSlash,
  FileQuestion,
  Scale,
  ShieldAlert,
  X,
} from 'lucide-react';

const ACTIONS: { value: 'FINDING_UPHELD' | 'FINDING_OVERTURNED' | 'EVIDENCE_REQUESTED'; label: string; hint: string }[] = [
  { value: 'FINDING_UPHELD', label: 'Uphold finding', hint: 'the claim really is a violation' },
  { value: 'FINDING_OVERTURNED', label: 'Overturn finding', hint: 'the claim is actually fine' },
  { value: 'EVIDENCE_REQUESTED', label: 'Request evidence', hint: 'not enough evidence either way' },
];

const fmt = (n: number | null | undefined): string => (n === null || n === undefined ? '—' : n.toFixed(3));

const ABSTENTION_HEAD = 'Argus will not automate this conclusion.';

/** 'factual_claim-010' is a machine identifier and the card already names the category, so the row
 *  shows only which fitted threshold version was in force; the full id stays on hover. */
function thresholdVersion(id: string): string {
  const tail = id.split('-').pop() || id;
  const n = Number(tail);
  return Number.isFinite(n) ? `v${n}` : tail;
}

/** The reason only, for when the headline is already on screen above it. */
function withoutHead(text: string): string {
  return text.startsWith(ABSTENTION_HEAD) ? text.slice(ABSTENTION_HEAD.length).trim() : text;
}

/** Where the conclusion sits between 0 and 1 against the calibrated ceiling. */
function ScoreBar({ score, threshold }: { score: number; threshold: number | null }) {
  return (
    <div className="mt-2">
      <div className="relative h-1.5 w-full rounded-full bg-white/10">
        <div
          className="absolute inset-y-0 left-0 rounded-full bg-gradient-to-r from-emerald-500/70 to-warn-500/70"
          style={{ width: `${Math.max(2, Math.min(100, score * 100))}%` }}
        />
        {threshold !== null && (
          <div
            className="absolute -top-1 h-3.5 w-0.5 bg-sakura-400"
            style={{ left: `${Math.min(100, threshold * 100)}%` }}
            title={`calibrated ceiling ${fmt(threshold)}`}
          />
        )}
      </div>
      <div className="mt-1 flex justify-between text-[11px] text-purple-300/60">
        <span title="Nonconformity score: how unlike the conclusions Argus has historically got right this case looks">
          risk score {fmt(score)}
        </span>
        <span title="Calibrated ceiling for this category — conclusions scoring above it are never automated">
          ceiling {fmt(threshold)}
        </span>
      </div>
    </div>
  );
}

function CitationList({ label, items, tone }: { label: string; items: Prediction['evidence']['supporting']; tone: string }) {
  return (
    <div>
      <p className={`text-[11px] font-semibold ${tone}`}>{label}</p>
      {items.length === 0 ? (
        <p className="text-[11px] text-purple-300/50">none</p>
      ) : (
        <ul className="mt-1 space-y-1">
          {items.map((c, i) => (
            <li key={`${c.knowledge_item_id}-${i}`} className="text-[11px] leading-snug text-purple-100/80">
              <span className="font-semibold text-white">{c.title || 'Unresolved citation'}</span>
              <span className="text-purple-300/60">
                {c.version ? ` v${c.version}` : ''} · {humanLabel(c.status)} · {humanLabel(c.relation)}
              </span>
              {c.excerpt && <p className="truncate text-purple-300/60">“{c.excerpt}”</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function PredictionBlock({
  prediction,
  finding,
  onResolved,
}: {
  prediction: Prediction;
  finding: ReviewFinding | undefined;
  onResolved: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // `busy` alone cannot stop this: two clicks in the same tick both read the still-null state, and
  // the second POST then only reaches the server after the first has been accepted. This ref flips
  // synchronously. The server's row lock is what protects against a *different* reviewer resolving
  // the same abstention at the same moment — that case can't be prevented here and must be refused.
  const sending = useInFlight();
  const { toast } = useToast();

  const submit = async (action: (typeof ACTIONS)[number]['value']) => {
    // A second click would post a second resolution: the server rejects it as a repeat, but the
    // counts on screen and the reviewer's belief about what got recorded are already wrong.
    if (!sending.begin(prediction.id)) return;
    setBusy(action);
    setError(null);
    try {
      await resolveAbstention(prediction.review_id, prediction.id, {
        action,
        reason: reason.trim() || `Reviewer ${action.toLowerCase().replace(/_/g, ' ')}`,
      });
      setReason('');
      setOpen(false);
      onResolved();
      toast(
        'Your decision is recorded alongside the calibrated outcome. The original score and outcome are kept unchanged.',
        'success'
      );
    } catch (e: any) {
      setError(
        e instanceof ApiError
          ? e.message
          : `The decision did not reach the server. ${e instanceof Error ? e.message : ''}`.trim()
      );
    } finally {
      sending.end(prediction.id);
      setBusy(null);
    }
  };

  const p = prediction;
  const needsHuman = p.outcome === 'ABSTAINED' && !p.human_resolved;
  // The pending-decision call-out below states the headline itself, so the paragraph carries only
  // the reason rather than the same sentence twice.
  const explanation = needsHuman && !open ? withoutHead(p.explanation) : p.explanation;
  // An empty evidence column reads as noise next to a populated one, so only what exists is shown.
  const evidenceBlocks = [
    p.evidence.supporting.length > 0 && (
      <CitationList key="supporting" label="Supporting evidence" items={p.evidence.supporting} tone="text-emerald-400/80" />
    ),
    p.evidence.conflicting.length > 0 && (
      <CitationList key="conflicting" label="Conflicting sources" items={p.evidence.conflicting} tone="text-red-400/80" />
    ),
    p.evidence.gaps.length > 0 && (
      <div key="gaps">
        <p className="text-[11px] font-semibold text-warn-400/80">Evidence gaps</p>
        <ul className="mt-1 list-disc space-y-0.5 pl-4">
          {p.evidence.gaps.map((g, i) => (
            <li key={i} className="text-[11px] leading-snug text-purple-100/80">
              {g}
            </li>
          ))}
        </ul>
      </div>
    ),
  ].filter(Boolean);

  return (
    <div
      className={`rounded-xl border p-4 ${
        p.outcome === 'ABSTAINED' ? 'border-warn-500/35 bg-warn-500/[0.06]' : 'border-white/10 bg-white/[0.03]'
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={outcomeBadge(p.outcome)} className="gap-1">
            {p.outcome === 'ABSTAINED' ? (
              <CircleSlash className="h-3 w-3" />
            ) : p.outcome === 'ACCEPTED' ? (
              <Check className="h-3 w-3" />
            ) : (
              <X className="h-3 w-3" />
            )}
            {humanLabel(p.outcome)}
          </Badge>
          <span className="text-xs font-semibold text-white">{humanLabel(p.category)}</span>
          <Badge variant={p.calibrated ? 'success' : 'secondary'} title={p.calibrated ? 'A threshold was fitted for this category from labelled data' : 'No fitted threshold exists for this category, so nothing is automated'}>
            {p.calibrated ? 'Calibrated' : 'Not calibrated'}
          </Badge>
          <span className="text-[11px] text-purple-300/60">
            Argus predicted {humanLabel(p.predicted_label)}
            {p.calibration_version && (
              <>
                {' · threshold '}
                <span title={`Calibration ${p.calibration_version}`}>{thresholdVersion(p.calibration_version)}</span>
              </>
            )}
          </span>
        </div>
        {finding && (
          <span className="max-w-[45%] truncate text-[11px] text-purple-300/70" title={finding.original_text}>
            “{finding.original_text}”
          </span>
        )}
      </div>

      <ScoreBar score={p.score} threshold={p.threshold} />

      {explanation && <p className="mt-3 text-[11.5px] leading-relaxed text-purple-100/85">{explanation}</p>}

      {p.gates.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {p.gates.map((g) => (
            <Badge key={g} variant="outline" className="text-[11px]">
              <ShieldAlert className="mr-1 h-3 w-3" />
              {humanLabel(g)}
            </Badge>
          ))}
        </div>
      )}

      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        {evidenceBlocks.length > 0 ? (
          evidenceBlocks
        ) : (
          <p className="text-[11px] text-purple-300/55">No rule evidence is attached to this conclusion.</p>
        )}
      </div>

      {p.reasons.length > 0 && (
        <details className="mt-3 text-[11px] text-purple-300/75">
          <summary className="cursor-pointer font-semibold text-purple-200/80">
            Why Argus reached this outcome
          </summary>
          <ul className="mt-1 list-disc space-y-1 pl-4">
            {p.reasons.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </details>
      )}

      {p.human_resolved ? (
        <div className="mt-3 rounded-lg border border-white/10 bg-ink-900/50 p-3">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="secondary">{humanLabel(p.human_action)}</Badge>
            <Badge variant={humanAgreementBadge(p.human_agreement)}>
              {p.human_agreement
                ? `automated call ${p.human_agreement === 'CORRECT' ? 'matched' : 'did not match'} the reviewer`
                : 'Argus abstained, so there was no machine call to judge'}
            </Badge>
            <span className="text-[11px] text-purple-300/60" title="The answer a reviewer recorded, used to score the machine">reviewer answer: {humanLabel(p.human_gold_label)}</span>
          </div>
          {p.human_reason && <p className="mt-1.5 text-[11px] text-purple-100/80">{p.human_reason}</p>}
          <p className="mt-1.5 text-[11px] text-purple-300/55">
            Recorded{' '}
            {p.resolved_at ? (
              <span title={absoluteTime(p.resolved_at)}>{relativeTime(p.resolved_at)}</span>
            ) : (
              'just now'
            )}
            . The automated outcome
            ({humanLabel(p.outcome)}, score {fmt(p.score)}) is kept unchanged as the audit record.
          </p>
        </div>
      ) : needsHuman ? (
        <div className="mt-3 rounded-lg border border-warn-500/25 bg-ink-900/40 p-3">
          {open ? (
            <div className="space-y-2">
              <Textarea
                label="Justification (stored with the decision)"
                value={reason}
                rows={2}
                onChange={(e) => setReason(e.target.value)}
                placeholder="What the reviewer concluded and why"
              />
              {error && <p className="text-[11px] text-red-400">{error}</p>}
              <div className="flex flex-wrap items-center gap-2">
                {ACTIONS.map((a) => (
                  <Button
                    key={a.value}
                    size="sm"
                    variant={a.value === 'FINDING_UPHELD' ? 'destructive' : 'outline'}
                    isLoading={busy === a.value}
                    disabled={!!busy && busy !== a.value}
                    onClick={() => submit(a.value)}
                    title={a.hint}
                  >
                    {a.label}
                  </Button>
                ))}
                <Button size="sm" variant="ghost" onClick={() => setOpen(false)} disabled={!!busy}>
                  Cancel
                </Button>
              </div>
              <p className="text-[11px] text-purple-300/55">
                Saved to the {humanLabel(p.category)} evaluation set as real reviewer data.
              </p>
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="flex items-center gap-1.5 text-[11px] text-warn-300/90">
                <AlertTriangle className="h-3.5 w-3.5" />
                Argus will not automate this conclusion.
              </p>
              <Button size="sm" onClick={() => setOpen(true)}>
                <FileQuestion className="mr-1 h-3.5 w-3.5" />
                Decide
              </Button>
            </div>
          )}
        </div>
      ) : (
        <p className="mt-3 text-[11px] text-purple-300/55">
          Automated under threshold {p.calibration_version ? thresholdVersion(p.calibration_version) : '—'} at risk
          α={p.alpha ?? '—'} — no human action needed; approve and reject still govern publication.
        </p>
      )}
    </div>
  );
}

export function PredictionCard({
  reviewId,
  findings,
  onChanged,
}: {
  reviewId: string;
  findings: ReviewFinding[];
  onChanged?: () => void;
}) {
  const predictions = useResource(() => listReviewPredictions(reviewId), {
    deps: [reviewId],
    isEmpty: (r) => r.items.length === 0,
  });
  const items = predictions.data?.items;

  const byId: Record<string, ReviewFinding> = {};
  findings.forEach((f) => (byId[f.id] = f));
  const awaitingHuman = (items || []).filter((p) => p.outcome === 'ABSTAINED' && !p.human_resolved).length;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center justify-between text-sm font-bold text-white">
          <span className="flex items-center gap-2">
            <Scale className="h-4 w-4 text-amber-400" />
            Calibrated decision
          </span>
          <span className="text-[11px] font-medium text-purple-300/70">
            {predictions.isLoading
              ? 'checking reliability…'
              : `${awaitingHuman} of ${items?.length ?? 0} need a human`}
          </span>
        </CardTitle>
        <CardDescription className="text-xs text-purple-200/70">
          Automated only when the evidence passes its category's calibrated threshold.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <StateBlock
          resource={predictions}
          skeletonRows={2}
          errorTitle="The calibrated outcomes for this review could not be loaded"
          emptyTitle="No calibrated outcome was recorded"
          emptyBody="Nothing here was automated, so treat this review as needing a human. Outcomes appear once a review runs with selective prediction on."
        >
          {(r) => (
            <div className="space-y-3">
              {r.items.map((p) => (
                <PredictionBlock
                  key={p.id}
                  prediction={p}
                  finding={p.finding_id ? byId[p.finding_id] : undefined}
                  onResolved={() => {
                    predictions.refetch();
                    onChanged?.();
                  }}
                />
              ))}
            </div>
          )}
        </StateBlock>
      </CardContent>
    </Card>
  );
}
