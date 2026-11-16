'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth';
import {
  activateCalibration,
  ApiError,
  getCalibrationSummary,
  listAbstentions,
  runCalibration,
  seedDemoDataset,
} from '@/lib/api';
import type { AbstentionQueueItem, CategorySummary } from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { useToast } from '@/components/ui/toast';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { ErrorBlock, StaleBanner } from '@/components/ui/state-block';
import { LoadingSpinner } from '@/components/ui/spinner';
import { absoluteTime, counted, formatPercent, humanLabel, relativeTime, formatCount } from '@/lib/format';
import { EvaluationExamplesPanel } from '@/components/dashboard/evaluation-examples';
import {
  AlertTriangle,
  ArrowRight,
  Beaker,
  ChevronRight,
  CircleSlash,
  FlaskConical,
  Gauge,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';

const pct = (v: number | null | undefined): string =>
  v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`;
const num = (v: number | null | undefined): string =>
  v === null || v === undefined ? '—' : v.toFixed(3);

/** A metric only reads as a number when something was actually measured; otherwise it says so.
 *  The column header carries the label on wide screens, so the cell stays a number. */
function Value({
  label,
  value,
  measured,
  hint,
}: {
  label: string;
  value: string;
  measured: boolean;
  hint: string;
}) {
  return (
    <span
      className={`text-[11px] tabular-nums ${measured ? 'text-white/85' : 'text-white/35'}`}
      title={hint}
    >
      <span className="mr-1 text-white/40 sm:hidden">{label}</span>
      {value}
    </span>
  );
}

/** Selective risk against coverage — the trade the calibration is configured to make. */
function RiskCoverageChart({
  points,
}: {
  points: { coverage: number | null; selective_risk: number | null }[];
}) {
  const usable = points.filter((p) => p.coverage !== null && p.selective_risk !== null);
  // Two points make a trade-off line; one makes a dot that promises a trend it cannot show.
  if (usable.length < 2) return null;
  const w = 220;
  const h = 92;
  const path = usable
    .map(
      (p, i) =>
        `${i === 0 ? 'M' : 'L'}${(p.coverage as number) * w},${h - (p.selective_risk as number) * h}`
    )
    .join(' ');
  return (
    <div>
      <svg viewBox={`0 0 ${w} ${h}`} className="h-24 w-full" role="img" aria-label="Selective risk against coverage">
        <line x1="0" y1={h} x2={w} y2={h} className="stroke-white/15" strokeWidth="1" />
        <line x1="0" y1="0" x2="0" y2={h} className="stroke-white/15" strokeWidth="1" />
        <path d={path} fill="none" className="stroke-amber-400" strokeWidth="2" />
        {usable.map((p, i) => (
          <circle
            key={i}
            cx={(p.coverage as number) * w}
            cy={h - (p.selective_risk as number) * h}
            r="2"
            className="fill-warn-400"
          />
        ))}
      </svg>
      <p className="text-[11px] text-purple-300/70">
        coverage (x) against selective risk (y); lower and further right is better.
      </p>
    </div>
  );
}

const ROW =
  'sm:grid-cols-[minmax(7.5rem,1.5fr)_minmax(6rem,1fr)_repeat(4,minmax(3.25rem,0.7fr))_auto]';

/** One category, one line. The numbers a reviewer acts on stay in the row; how they were produced
 *  opens underneath, so six categories read as a table instead of six stacked report cards. */
function CategoryRow({
  cat,
  canAdmin,
  busy,
  onRun,
  onActivate,
}: {
  cat: CategorySummary;
  canAdmin: boolean;
  busy: string | null;
  onRun: (category: string) => void;
  onActivate: (cat: CategorySummary, confirmUncalibrated: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const [confirmActivate, setConfirmActivate] = useState(false);
  const cal = cat.calibration;
  const m = cat.measured;
  const latestIsActive = !!cal && cat.latest_run_id === cal.id;
  const latestIsUncalibrated = cat.latest_run_status === 'INSUFFICIENT_DATA';
  const demoOnly = !!cal && cal.real_examples === 0 && cal.demo_examples > 0;

  const state = !cat.supported
    ? { label: 'never automated', tone: 'text-white/40', title: 'This category is out of automation scope: a reviewer decides every conclusion.' }
    : cal && cal.status === 'VALID'
    ? {
        label: 'validated',
        tone: 'text-emerald-300',
        title: `${cal.version} · ceiling ${num(cal.threshold)} on the evidence score at α=${cal.alpha}`,
      }
    : { label: 'not calibrated', tone: 'text-amber-300', title: 'No valid threshold fitted from reviewer-labelled examples, so conclusions here abstain.' };

  return (
    <div className={`${cat.supported ? '' : 'opacity-70'}`}>
      <div className={`grid grid-cols-2 items-center gap-x-3 gap-y-1 px-3 py-2 ${ROW}`}>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="col-span-2 flex min-w-0 items-center gap-1.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400 sm:col-span-1 sm:rounded"
        >
          <ChevronRight className={`h-3.5 w-3.5 shrink-0 text-white/40 transition-transform ${open ? 'rotate-90' : ''}`} />
          <span className="truncate text-[11.5px] font-semibold text-white">{humanLabel(cat.category)}</span>
        </button>

        {/* One band on narrow screens, separate grid cells from sm up - see ROW. */}
        <div className="col-span-2 flex flex-wrap items-center gap-x-3 gap-y-0.5 sm:contents">
          <span className={`text-[11px] font-medium ${state.tone}`} title={state.title}>
            {state.label}
            {demoOnly && <Beaker className="ml-1 inline h-3 w-3 align-[-2px] text-amber-300" />}
          </span>
          <Value
            label="coverage"
            value={pct(m.coverage)}
            measured={m.evaluated > 0}
            hint={`${m.automated} of ${m.evaluated} conclusions automated (${m.by_outcome.ACCEPTED} accepted, ${m.by_outcome.REJECTED} rejected).`}
          />
          <Value
            label="abstained"
            value={pct(m.abstention_rate)}
            measured={m.evaluated > 0}
            hint={`${m.abstained} routed to a human; ${m.pending_abstentions} unresolved. ${m.uncalibrated} abstained because no calibration applied.`}
          />
          <Value
            label="error"
            value={pct(m.selective_risk)}
            measured={m.selective_risk !== null}
            hint={`${m.errors_on_automated} overturned by a reviewer of ${m.labelled_automated} labelled automated decisions. ${m.unlabelled_automated} have no label yet.`}
          />
          <Value
            label="examples"
            value={formatCount(cat.dataset.examples)}
            measured={cat.dataset.examples > 0}
            hint={`${cat.dataset.human_resolutions + cat.dataset.imported} reviewer-labelled · ${cat.dataset.demo} demonstration`}
          />
        </div>

        <div className="col-span-2 flex items-center justify-end gap-1.5 sm:col-span-1">
          <Button
            size="sm"
            variant="outline"
            className="h-6 px-2 text-[11px]"
            isLoading={busy === `run:${cat.category}`}
            disabled={!cat.supported || (!!busy && busy !== `run:${cat.category}`)}
            onClick={() => onRun(cat.category)}
            title={
              !cat.supported
                ? 'This category is out of automation scope in the current configuration, so there is nothing to fit.'
                : "Fit a threshold from this category's labelled examples and record it as a calibration version."
            }
          >
            <FlaskConical className="mr-1 h-3 w-3" />
            Calibrate
          </Button>
          {confirmActivate ? (
            <>
              <Button
                size="sm"
                variant="destructive"
                className="h-6 px-2 text-[11px]"
                isLoading={busy === `activate:${cat.category}`}
                onClick={() => {
                  setConfirmActivate(false);
                  if (cat.latest_run_id) onActivate(cat, true);
                }}
              >
                Activate anyway
              </Button>
              <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px]" onClick={() => setConfirmActivate(false)}>
                Cancel
              </Button>
            </>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              className="h-6 px-2 text-[11px] text-white/70 hover:text-white"
              disabled={!canAdmin || !cat.latest_run_id || latestIsActive || (!!busy && busy !== `activate:${cat.category}`)}
              isLoading={busy === `activate:${cat.category}`}
              onClick={() => {
                if (!cat.latest_run_id) return;
                if (latestIsUncalibrated) setConfirmActivate(true);
                else onActivate(cat, false);
              }}
              title={
                !canAdmin
                  ? 'Only a workspace admin can put a calibration in force.'
                  : latestIsUncalibrated
                  ? 'Too few labelled examples to fit a threshold. Activating changes the stamp only; this category keeps abstaining.'
                  : latestIsActive
                  ? 'The live threshold is already the latest run.'
                  : 'Make the latest calibration run the live threshold for this category.'
              }
            >
              Activate
            </Button>
          )}
        </div>
      </div>

      {open && (
        <div className="mx-3 mb-2 space-y-1.5 rounded-lg border border-white/10 bg-white/[0.02] px-3 py-2.5 text-[11px] leading-snug text-purple-200/70">
          {cal ? (
            <p title={`margin ${cal.threshold_margin} · min n=${cal.min_samples} · ${cal.labelled} labelled of ${cal.calibration_size}`}>
              Ceiling {num(cal.threshold)} at α={cal.alpha}: a conclusion automates only when its evidence
              score sits below it. {cal.real_examples} real and {cal.demo_examples} demonstration examples
              were fitted from
              {cat.last_run_at ? (
                <>
                  , <span title={absoluteTime(cat.last_run_at)}>last fitted {relativeTime(cat.last_run_at)}</span>
                </>
              ) : (
                '.'
              )}
            </p>
          ) : (
            <p>No threshold has been fitted for this category, so Argus abstains rather than automates.</p>
          )}
          {cal && cal.status !== 'VALID' && (
            <p className="flex items-start gap-1.5 text-warn-300/90">
              <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
              {cal.detail}
            </p>
          )}
          {cat.runs > 0 && (
            <p className="text-purple-300/60">
              {counted(cat.runs, 'calibration run')} recorded
              {cal?.dataset_version ? ` · dataset ${cal.dataset_version}` : ''}
            </p>
          )}
          {m.automated > 0 && (
            <p className="text-purple-300/60">
              Error on auto counts only the {formatCount(m.labelled_automated)} automated decision
              {m.labelled_automated === 1 ? '' : 's'} a reviewer has labelled; the{' '}
              {formatCount(m.unlabelled_automated)} without a label are excluded, so it is not a
              production accuracy figure.
            </p>
          )}
          {cat.dataset.score_version_mismatch > 0 && (
            <p className="text-warn-300/90">
              {cat.dataset.score_version_mismatch} examples scored by an older score function — excluded from fitting.
            </p>
          )}
          {m.curve.filter((p) => p.coverage !== null && p.selective_risk !== null).length >= 2 && (
            <div className="max-w-sm pt-1">
              <RiskCoverageChart points={m.curve} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** One row per piece of content. A review that abstained in three categories is one decision for a
 *  reviewer, and three identical titles on screen read as a broken list. */
function groupByReview(queue: AbstentionQueueItem[]) {
  const byReview = new Map<string, { head: AbstentionQueueItem; categories: AbstentionQueueItem[] }>();
  for (const q of queue) {
    const group = byReview.get(q.review_id);
    if (group) {
      if (!group.categories.some((c) => c.category === q.category)) group.categories.push(q);
    } else byReview.set(q.review_id, { head: q, categories: [q] });
  }
  return [...byReview.values()];
}

/** Every row here abstains, so the explanation's opening sentence repeats the heading. The reason
 *  is what a reviewer acts on, and the untouched full text stays one hover away. */
function whyReview(q: AbstentionQueueItem): string {
  const why = q.explanation.replace(/^Argus will not automate this conclusion\.\s*/, '').trim();
  return why || q.explanation;
}

export function CalibrationPanel() {
  const { memberships, currentOrg } = useAuth();
  const canAdmin = memberships.find((m) => m.org_id === currentOrg?.id)?.role === 'ADMIN';
  const { toast } = useToast();

  const [busy, setBusy] = useState<string | null>(null);
  const [includeDemo, setIncludeDemo] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const data = useResource(
    () =>
      Promise.all([getCalibrationSummary(), listAbstentions({ limit: 8, unresolved_only: true })]).then(
        ([summary, q]) => ({ summary, queue: q.items })
      ),
    { deps: [], isEmpty: (r) => r.summary.categories.length === 0 }
  );
  const summary = data.data?.summary ?? null;
  const queue: AbstentionQueueItem[] = data.data?.queue ?? [];

  /** A ticked checkbox is part of the next fit, so it is initialised from the server, not guessed. */
  React.useEffect(() => {
    if (summary) setIncludeDemo(summary.config.include_demo_by_default);
  }, [summary]);

  /** The message a failed write shows. A read failure has its own block, with a Retry on it. */
  const explain = (err: unknown, fallback: string) =>
    err instanceof ApiError ? err.message : `${fallback} ${err instanceof Error ? err.message : ''}`.trim();

  const handleRun = async (category: string) => {
    if (busy) return;
    setBusy(`run:${category}`);
    setActionError(null);
    setNotice(null);
    try {
      const run = await runCalibration({ category, include_demo: includeDemo });
      if (run.status === 'VALID') {
        setNotice(
          `Fitted ${humanLabel(category)} at ${num(run.threshold)} from ${run.n_labelled} labelled examples ` +
            `(${run.n_demo} demonstration / ${run.n_real} real). Activate to put it in force.`
        );
      } else {
        setActionError(`${humanLabel(category)} stayed uncalibrated — ${run.detail}`);
      }
      data.refetch();
    } catch (e: any) {
      setActionError(explain(e, 'The calibration run did not start.'));
    } finally {
      setBusy(null);
    }
  };

  const handleActivate = async (cat: CategorySummary, confirmUncalibrated: boolean) => {
    if (!cat.latest_run_id || busy) return;
    setBusy(`activate:${cat.category}`);
    setActionError(null);
    setNotice(null);
    try {
      const run = await activateCalibration(cat.latest_run_id, confirmUncalibrated);
      setNotice(
        run.status === 'VALID'
          ? `${run.version} is live for ${humanLabel(run.category)}; new conclusions there can be automated under its ceiling.`
          : `${run.version} is active for ${humanLabel(run.category)}, but not valid — its conclusions still go to reviewers.`
      );
      data.refetch();
    } catch (e: any) {
      setActionError(explain(e, 'Activation failed.'));
    } finally {
      setBusy(null);
    }
  };

  const handleSeed = async () => {
    if (busy) return;
    setBusy('seed');
    setActionError(null);
    setNotice(null);
    try {
      const r = await seedDemoDataset();
      setNotice(
        `${counted(r.created, 'demonstration example')} created across ` +
          `${counted(r.categories.length, 'category')} (${r.dataset_version}). ` +
          'Labelled as demonstration data; excluded from fitting unless explicitly included.'
      );
      data.refetch();
    } catch (e: any) {
      setActionError(explain(e, 'The demonstration dataset was not created.'));
    } finally {
      setBusy(null);
    }
  };

  if (data.isLoading && !summary) {
    return (
      <Card>
        <CardContent className="flex items-center gap-2 py-8 text-xs text-purple-300/70">
          <LoadingSpinner size="sm" className="text-amber-400" /> Loading calibration…
        </CardContent>
      </Card>
    );
  }

  if (!summary) {
    return (
      <Card>
        <CardContent className="py-6">
          <ErrorBlock
            error={data.error ?? new Error('Calibration data is unavailable.')}
            onRetry={data.refetch}
            title="Calibration and evaluation data could not be loaded"
          />
        </CardContent>
      </Card>
    );
  }

  const demoRows = summary.categories.reduce((a, c) => a + c.dataset.demo, 0);
  const realRows = summary.categories.reduce(
    (a, c) => a + c.dataset.human_resolutions + c.dataset.imported,
    0
  );
  const evaluated = summary.categories.reduce((a, c) => a + c.measured.evaluated, 0);
  const measuredIsReal = realRows > 0 && evaluated > 0;

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <CardTitle className="flex items-center gap-2 text-sm font-bold text-white">
              <Gauge className="h-4 w-4 text-amber-400" />
              Calibration &amp; Evaluation
            </CardTitle>
            <CardDescription
              className="mt-1 max-w-2xl text-[11px] text-purple-200/70"
              title={summary.method.description}
            >
              A conclusion is automated only when its evidence clears a threshold fitted from reviewer-labelled
              examples of the same kind.
            </CardDescription>
            <p
              className="mt-1 text-[11px] text-purple-300/60 tabular-nums"
              title={`score function ${summary.method.score_version} · margin ${summary.config.threshold_margin} · ${summary.method.description}`}
            >
              Target error {formatPercent(summary.config.alpha, 0)} · minimum{' '}
              {summary.config.min_samples} labelled examples
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <Link href="/reviews?filter=ABSTAIN">
              <Button variant="outline" size="sm" className="h-7 gap-1.5 text-xs">
                <CircleSlash className="h-3.5 w-3.5" />
                Abstention queue ({summary.queue.pending})
              </Button>
            </Link>
            <Button
              size="sm"
              variant="outline"
              className="h-7 gap-1.5 text-xs"
              isLoading={busy === 'seed'}
              disabled={!canAdmin || (!!busy && busy !== 'seed')}
              onClick={handleSeed}
              title={
                canAdmin
                  ? 'Insert a small synthetic evaluation set so the mechanism can be demonstrated before real labels exist.'
                  : 'Only workspace admins can seed the demonstration dataset.'
              }
            >
              <Sparkles className="h-3.5 w-3.5" />
              Seed demo dataset
            </Button>
          </div>
        </div>

        <div
          className={`mt-3 flex flex-wrap items-start gap-2 rounded-lg border px-3 py-2 text-[11px] leading-snug ${
            measuredIsReal
              ? 'border-emerald-500/30 bg-emerald-500/[0.07] text-emerald-200/90'
              : 'border-warn-500/30 bg-warn-500/[0.07] text-warn-200/90'
          }`}
        >
          {measuredIsReal ? (
            <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          ) : (
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          )}
          <span>
            {measuredIsReal ? (
              <>
                <strong className="font-semibold">Measured</strong> from{' '}
                {formatCount(realRows)} reviewer-labelled examples and {formatCount(evaluated)} live
                predictions in this workspace.
              </>
            ) : (
              <>
                <strong className="font-semibold">Not production metrics</strong> —{' '}
                {evaluated > 0
                  ? `${formatCount(evaluated)} live predictions, none reviewer-labelled yet`
                  : 'no live predictions recorded'}
                {' '}against {formatCount(demoRows)} demonstration and {formatCount(realRows)} real rows.
                This validates the mechanism, not accuracy.
              </>
            )}
          </span>
        </div>

        <label
          className="mt-2 flex cursor-pointer items-center gap-2 text-[11px] text-purple-200/75"
          title="Off: thresholds come only from real reviewer labels. On: clearly-labelled demonstration rows may be fitted too."
        >
          <input
            type="checkbox"
            checked={includeDemo}
            onChange={(e) => setIncludeDemo(e.target.checked)}
            className="rounded border-white/25 bg-white/5 text-amber-400 focus:ring-amber-400"
          />
          Include demonstration rows when fitting new thresholds
        </label>

        {actionError && (
          <p role="alert" className="mt-2 text-[11px] text-red-400">
            {actionError}
          </p>
        )}
        {notice && <p className="mt-2 text-[11px] text-emerald-300/90">{notice}</p>}
        {data.isStale && <div className="mt-2"><StaleBanner onRetry={data.refetch} /></div>}
      </CardHeader>

      <CardContent className="space-y-3">
        <div className="rounded-xl border border-white/10 bg-white/[0.02]">
          <div className={`hidden grid-cols-2 gap-x-3 border-b border-white/10 px-3 py-1.5 sm:grid ${ROW}`}>
            {['Category', 'Calibration', 'Coverage', 'Abstained', 'Error', 'Examples', ''].map((h) => (
              <span key={h} className="text-[10px] font-semibold uppercase tracking-wide text-white/40">
                {h}
              </span>
            ))}
          </div>
          <div className="divide-y divide-white/[0.06]">
            {summary.categories
              .filter((c) => c.supported || c.dataset.examples > 0 || c.measured.evaluated > 0)
              .map((c) => (
                <CategoryRow
                  key={c.category}
                  cat={c}
                  canAdmin={canAdmin}
                  busy={busy}
                  onRun={handleRun}
                  onActivate={handleActivate}
                />
              ))}
          </div>
        </div>

        <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
          <details>
            <summary className="flex cursor-pointer list-none flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] font-semibold text-purple-300/80">
                What these numbers assume
                <span className="ml-1 tabular-nums font-normal text-purple-300/50">
                  ({summary.method.assumptions.length})
                </span>
              </span>
              <span className="text-[11px] text-purple-300/50 tabular-nums">
                {formatCount(summary.queue.abstained)} abstentions · {formatCount(summary.queue.resolved)} resolved
              </span>
            </summary>
            <ul className="mt-2 list-disc space-y-1 pl-4 text-[11px] leading-snug text-purple-200/70">
              {summary.method.assumptions.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </details>
        </div>

        <div>
          <p className="mb-2 text-[11px] font-semibold text-purple-300/80">Needs a reviewer</p>
          {queue.length === 0 ? (
            <p className="rounded-lg border border-dashed border-white/15 px-3 py-2.5 text-[11px] text-purple-300/60">
              No unresolved abstentions.
            </p>
          ) : (
            <div className="space-y-2">
              {groupByReview(queue).map(({ head: q, categories }) => (
                <div
                  key={q.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn-500/25 bg-warn-500/[0.05] px-3 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <Link
                      href={`/reviews/${q.review_id}`}
                      className="block truncate text-[11.5px] font-semibold text-white hover:text-amber-300"
                    >
                      {q.title}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      {categories.slice(0, 3).map((c) => (
                        <Badge
                          key={c.id}
                          variant={c.calibrated ? 'secondary' : 'outline'}
                          className="text-[11px]"
                          title={
                            c.calibrated
                              ? `threshold ${c.calibration_version}`
                              : 'no threshold fitted for this category yet'
                          }
                        >
                          {humanLabel(c.category)}
                        </Badge>
                      ))}
                      {categories.length > 3 && (
                        <span className="text-[11px] text-purple-300/60">
                          +{categories.length - 3} categories
                        </span>
                      )}
                    </div>
                    {/* Every row abstains, so the sentence saying so adds nothing the heading does not. */}
                    <p
                      className="mt-1 line-clamp-1 text-[11px] leading-snug text-purple-200/65"
                      title={q.explanation}
                    >
                      {whyReview(q)}
                      {q.evidence_gaps.length > 0 && (
                        <span className="text-warn-300/85">
                          {' '}· missing {q.evidence_gaps[0]}
                          {q.evidence_gaps.length > 1 ? ` (+${q.evidence_gaps.length - 1})` : ''}
                        </span>
                      )}
                    </p>
                  </div>
                  <Link href={`/reviews/${q.review_id}`} className="shrink-0">
                    <Button size="sm" variant="outline" className="h-7 gap-1 text-[11px]">
                      Review <ArrowRight className="h-3 w-3" />
                    </Button>
                  </Link>
                </div>
              ))}
            </div>
          )}
        </div>

        <EvaluationExamplesPanel />
      </CardContent>
    </Card>
  );
}
