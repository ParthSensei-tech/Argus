'use client';

export const dynamic = 'force-dynamic';

import React, { useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import Link from 'next/link';
import {
  ApiError,
  decideCorrection,
  decideReview,
  getFileUrl,
  getReview,
  rerunReview,
} from '@/lib/api';
import type {
  AgentRun,
  CorrectionSuggestion,
  Decision,
  ReviewDetail,
  ReviewFinding,
} from '@/lib/types';
import { Card, CardContent, CardDescription, CardHeader, CardTitle, CardFooter } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Alert } from '@/components/ui/alert';
import { Textarea } from '@/components/ui/textarea';
import { Dialog } from '@/components/ui/dialog';
import { LoadingSpinner } from '@/components/ui/spinner';
import { EmptyBlock, ErrorBlock, SkeletonBlock, StaleBanner } from '@/components/ui/state-block';
import { useResource } from '@/lib/useResource';
import { useInFlight } from '@/lib/useInFlight';
import { useToast } from '@/components/ui/toast';
import { absoluteTime, counted, engineLabel, engineNote, formatCount, humanLabel, identifierLabel, relativeTime, reviewStatusLabel, stageEngine } from '@/lib/format';
import { agentStatusBadge, automatedDecisionBadge, decisionBadge, outcomeBadge, riskBadge, severityBadge } from '@/lib/colors';
import { TracePanel } from '@/components/review/trace-panel';
import { PredictionCard } from '@/components/review/prediction-card';
import { RepairCard } from '@/components/review/repair-card';
import {
  ShieldCheck,
  RotateCw,
  Check,
  Clock,
  CheckCircle2,
  AlertTriangle,
  Layers,
  Activity,
  User,
  GitBranch,
  ShieldQuestion,
  ChevronDown,
  Video,
} from 'lucide-react';

function fmtTimestamp(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

type RegionLoc = { region?: { t_start?: number; t_end?: number; t?: number } };

function mediaSeekSeconds(loc: Record<string, unknown> | null | undefined): number | null {
  const region = (loc as RegionLoc | null | undefined)?.region;
  if (!region) return null;
  if (typeof region.t_start === 'number') return region.t_start;
  if (typeof region.t === 'number') return region.t;
  return null;
}

function seekArgusMedia(seconds: number) {
  const el = document.getElementById('argus-media-el') as HTMLMediaElement | null;
  if (!el) return;
  el.currentTime = seconds;
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  el.play().catch(() => {});
}

function sourceLocationLabel(loc: Record<string, unknown> | null | undefined): string {
  if (!loc) return '';
  const l = loc as { sheet?: string; cell?: string; row?: string; page?: number; slide?: number; paragraph?: number; section?: string } & RegionLoc;
  if (l.sheet && l.cell) return `${l.sheet}!${l.cell}${l.section ? ` · ${l.section}` : ''}`;
  if (l.sheet) return l.sheet;
  if (l.page) return `page ${l.page}`;
  if (l.slide) return `slide ${l.slide}`;
  if (typeof l.region?.t_start === 'number')
    return `${fmtTimestamp(l.region.t_start)}–${fmtTimestamp(l.region.t_end ?? l.region.t_start)}`;
  if (typeof l.region?.t === 'number') return `t=${fmtTimestamp(l.region.t)}`;
  if (l.paragraph !== undefined && l.paragraph !== null) return `paragraph ${l.paragraph + 1}`;
  return l.section || '';
}

export default function ReviewDetailPage() {
  const params = useParams<{ id: string }>();
  const reviewId = params?.id;
  const { toast } = useToast();

  // Correction Action Loading States
  const [actionLoading, setActionLoading] = useState<string | null>(null);

  // Provenance trace panel (open per-finding)
  const [openTrace, setOpenTrace] = useState<string | null>(null);

  // Decision Modal State
  const [decisionModalOpen, setDecisionModalOpen] = useState(false);
  const [selectedDecision, setSelectedDecision] = useState<Decision>('APPROVE');
  const [decisionReason, setDecisionReason] = useState('');
  const [overrideCritical, setOverrideCritical] = useState(false);
  const [decisionSubmitting, setDecisionSubmitting] = useState(false);

  // Rerun modal
  const [rerunModalOpen, setRerunModalOpen] = useState(false);
  const [editedText, setEditedText] = useState('');
  const [rerunSubmitting, setRerunSubmitting] = useState(false);
  /** One in-flight write per action. A decision, a re-run and a correction answer are all written
   *  once; the `*Submitting` flags above are React state and cannot stop two clicks in one tick. */
  const flight = useInFlight();

  /** A review in one of these states has a worker running on the server; the page follows it. */
  const ACTIVE_STATES = ['QUEUED', 'EXTRACTING', 'LOADING_KNOWLEDGE', 'ANALYZING', 'RESOLVING', 'CORRECTING'];

  const reviewResource = useResource(
    () => {
      if (!reviewId) throw new ApiError(404, 'This address does not name a review.');
      return getReview(reviewId);
    },
    {
      deps: [reviewId],
      pollMs: 2500,
      pollWhile: (data) => ACTIVE_STATES.includes(data.review.status),
    }
  );
  const detail = reviewResource.data;
  const reload = reviewResource.refetch;

  /** Server-side reasons are already sentences ("A repair can only be requested once…"); a
   *  network failure is not, so the two cases need different wording. */
  const explain = (err: unknown, fallback: string) =>
    err instanceof ApiError ? err.message : `${fallback} ${err instanceof Error ? err.message : ''}`.trim();

  const handleCorrectionDecision = async (correctionId: string, accept: boolean) => {
    if (!reviewId || !flight.begin(`correction:${correctionId}`)) return;
    setActionLoading(correctionId);
    try {
      await decideCorrection(reviewId, correctionId, accept);
      reload();
      toast(accept ? 'Correction accepted and recorded in the audit trail.' : 'Correction rejected — the original copy stands.', 'success');
    } catch (err) {
      toast(`The suggestion could not be saved: ${explain(err, 'Please try again.')}`, 'error');
    } finally {
      flight.end(`correction:${correctionId}`);
      setActionLoading(null);
    }
  };

  const handleDecisionSubmit = async () => {
    if (!reviewId || !flight.begin('decision')) return;
    setDecisionSubmitting(true);
    try {
      await decideReview(reviewId, {
        decision: selectedDecision,
        reason: decisionReason,
        override_critical: overrideCritical,
      });
      setDecisionModalOpen(false);
      reload();
      toast(`Decision recorded: ${humanLabel(selectedDecision)} — appended to the audit chain.`, 'success');
    } catch (err) {
      toast(`Decision not recorded: ${explain(err, 'Please try again.')}`, 'error');
    } finally {
      flight.end('decision');
      setDecisionSubmitting(false);
    }
  };

  const handleRerun = async () => {
    if (!reviewId || !flight.begin('rerun')) return;
    setRerunSubmitting(true);
    try {
      await rerunReview(reviewId, editedText || undefined);
      setRerunModalOpen(false);
      reload();
      toast('Re-run started; earlier conclusions stay as history.', 'success');
    } catch (err) {
      toast(`Re-run not started: ${explain(err, 'Please try again.')}`, 'error');
    } finally {
      flight.end('rerun');
      setRerunSubmitting(false);
    }
  };

  if (!detail) {
    if (reviewResource.isLoading) {
      return (
        <div className="space-y-4 py-6">
          <SkeletonBlock rows={5} />
        </div>
      );
    }
    // An error is a screen of its own. Before this, every failure below fell through to the
    // spinner above, so a 404, a malformed id and an expired token all looked like a slow review.
    return (
      <div className="mx-auto max-w-2xl space-y-4 py-16">
        <ErrorBlock
          error={reviewResource.error ?? new Error('This review is not available in your organisation.')}
          onRetry={reload}
          title="This review could not be opened"
        />
        <p className="text-xs text-purple-300/70">
          A review from another organisation exists, but is not yours to read.
        </p>
        <Link href="/reviews">
          <Button variant="outline" size="sm" className="gap-1.5 text-xs">
            Back to reviews
          </Button>
        </Link>
      </div>
    );
  }

  const { review, content, agents, findings, corrections, decisions } = detail;

  const criticalFindings = findings.filter(
    (f) => f.severity === 'CRITICAL' && !['SUPPORTED', 'NOT_APPLICABLE', 'INFO'].includes(f.status)
  );
  const hasCriticalBlocker = criticalFindings.length > 0;

  return (
    <div className="space-y-8">
      {/* Top Breadcrumb & Actions */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between border-b border-purple-900/40 pb-5">
        <div>
          <div className="flex items-center gap-2">
            <Link href="/reviews" className="text-xs text-purple-400/80 hover:text-amber-300">
              Reviews
            </Link>
            <span className="text-purple-600">/</span>
            <span className="font-mono text-xs text-purple-300/70">{review.id.slice(0, 8)}</span>
          </div>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-white">
            {content.title}
          </h1>
          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-purple-300/70">
            <span title="Content version" className="tabular-nums">v{content.version}</span>
            <span>•</span>
            <span title="Input modality" className="font-medium text-amber-300">{humanLabel(content.input_type)}</span>
            <span>•</span>
            <span title="Channel">{identifierLabel(content.channel)}</span>
            <span>•</span>
            <span title="Audience">{identifierLabel(content.audience)}</span>
            {review.ai_mode && (
              <>
                <span>•</span>
                <Badge
                  variant={
                    review.ai_mode === 'live'
                      ? 'success'
                      : review.ai_mode === 'hybrid'
                        ? 'warning'
                        : review.ai_mode === 'degraded'
                          ? 'destructive'
                          : 'secondary'
                  }
                  title={engineNote(review.ai_mode)}
                >
                  {engineLabel(review.ai_mode)}
                </Badge>
              </>
            )}
          </div>
        </div>

        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setEditedText(content.raw_text);
              setRerunModalOpen(true);
            }}
            className="gap-1.5"
          >
            <RotateCw className="h-3.5 w-3.5" />
            Edit & Re-run
          </Button>

          {review.status === 'AWAITING_REVIEW' && (
            <Button
              onClick={() => {
                setSelectedDecision('APPROVE');
                setDecisionModalOpen(true);
              }}
              className="gap-2 font-semibold"
            >
              <Check className="h-4 w-4" />
              Decide
            </Button>
          )}

          {review.decision && (
            <div className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-purple-950/60 px-3 py-1.5">
              <span className="text-xs text-purple-300/80" title="Recorded by a reviewer, not by Argus">
                Human decision:
              </span>
              <Badge variant={decisionBadge(review.decision)}>
                {humanLabel(review.decision)}
              </Badge>
            </div>
          )}
        </div>
      </div>

      {/* A poll that failed leaves the last good review on screen. Saying so is the difference
          between "this is the state of the review" and "this is the state as of 14:02". */}
      {reviewResource.isStale && <StaleBanner onRetry={reload} />}

      {/* Review Status Banner */}
      <Card
        className={[
          'border-l-4',
          review.status === 'COMPLETED'
            ? 'border-l-emerald-500 bg-emerald-950/20'
            : review.status === 'FAILED'
            ? 'border-l-red-500 bg-red-950/20'
            : review.status === 'AWAITING_REVIEW'
            ? 'border-l-warn-500 bg-warn-950/20'
            : 'border-l-sakura-500 bg-sakura-950/20',
        ].join(' ')}
      >
        <CardContent className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between p-4">
          <div className="flex items-center gap-3">
            {review.status === 'COMPLETED' ? (
              <CheckCircle2 className="h-6 w-6 text-emerald-400" />
            ) : review.status === 'FAILED' ? (
              <AlertTriangle className="h-6 w-6 text-red-400" />
            ) : review.status === 'AWAITING_REVIEW' ? (
              <Clock className="h-6 w-6 text-warn-400" />
            ) : (
              <LoadingSpinner size="default" className="text-amber-400" />
            )}
            <div>
              <div className="flex items-center gap-2">
                <h4 className="text-sm font-semibold text-white" title={review.status}>
                  {reviewStatusLabel(review.status)}
                </h4>
                {review.risk ? (
                  <Badge variant={riskBadge(review.risk)} title="Measured risk level">
                    {humanLabel(review.risk)} risk
                  </Badge>
                ) : ['AWAITING_REVIEW', 'COMPLETED', 'FAILED'].includes(review.status) ? (
                  <Badge variant="outline" title="Risk could not be measured for this review">
                    risk not reported
                  </Badge>
                ) : null}
                {review.automated_decision && (
                  <Badge variant={automatedDecisionBadge(review.automated_decision)} title="Argus's machine recommendation, from the selective-prediction pass — the human decision is recorded separately">
                    {humanLabel(review.automated_decision)}
                  </Badge>
                )}
                {review.abstention_count > 0 && (
                  <Badge variant="warning" className="tabular-nums">
                    {formatCount(review.abstention_count)} awaiting a human
                  </Badge>
                )}
              </div>
              <p className="text-xs text-purple-200/70 mt-0.5">
                {review.status === 'AWAITING_REVIEW'
                  ? 'All agents finished — review the findings and record your decision.'
                  : review.status === 'COMPLETED'
                  ? `Decision recorded: ${humanLabel(review.decision)} — appended to the audit chain.`
                  : review.status === 'FAILED'
                  ? `Stopped: ${review.error}`
                  : `Started ${relativeTime(review.created_at)}; this page refreshes as each agent finishes.`}
              </p>
            </div>
          </div>

          <Link href="/graph">
            <Button variant="outline" size="sm" className="gap-1.5 text-xs shrink-0">
              <GitBranch className="h-3.5 w-3.5 text-amber-400" />
              Trace in graph
            </Button>
          </Link>
        </CardContent>
      </Card>

      {decisions.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle
              className="text-xs font-semibold text-purple-300/80 flex items-center gap-2"
              title="Newest first. A re-run never deletes an earlier decision — this is the evidence a human decided."
            >
              <User className="h-3.5 w-3.5 text-amber-400" />
              Decision history ({formatCount(decisions.length)})
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {decisions.map((d) => (
              <div
                key={d.id}
                className="flex flex-col gap-1 rounded-xl border border-purple-800/50 bg-purple-950/40 p-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="flex items-center gap-2">
                  <Badge variant={decisionBadge(d.decision)} className="text-[11px]">
                    {humanLabel(d.decision)}
                  </Badge>
                  {d.override_critical && (
                    <Badge variant="destructive" className="text-[11px]">
                      critical override
                    </Badge>
                  )}
                  <span className="text-purple-200/80">{d.reason || 'No reason recorded.'}</span>
                </div>
                <span className="text-[11px] text-purple-300/60" title={absoluteTime(d.created_at)}>
                  {relativeTime(d.created_at)}
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {review.coverage_note && (
        <Alert variant="warning" title="Part of this review ran without a model">
          {review.coverage_note}
        </Alert>
      )}

      {/* Calibrated decision: automate only what the calibration supports, abstain otherwise */}
      <PredictionCard reviewId={review.id} findings={findings} onChanged={reload} />
      {review.selective_explanation && (
        <p className="-mt-3 text-[11px] leading-relaxed text-purple-300/70">
          {review.selective_explanation}
        </p>
      )}

      {/* 7-Agent Execution Architecture Telemetry */}
      <Card>
        <CardHeader className="pb-3">
          <CardTitle
            className="text-sm font-semibold flex items-center justify-between text-white"
            title="Each agent runs against its own output schema; validated results appear here as they finish."
          >
            <span className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-amber-400" />
              Agent runs
            </span>
            <span className="text-[11px] font-normal text-purple-300/60">
              Correlation ID: <code className="font-mono text-sakura-300">{review.correlation_id.slice(0, 8)}</code>
            </span>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            {agents.map((ag) => {
              const tokens = (ag.tokens_in || 0) + (ag.tokens_out || 0);
              const engine = stageEngine(ag.model, tokens);
              return (
                <div
                  key={ag.id}
                  className="rounded-xl border border-purple-800/40 bg-purple-950/40 p-3 text-xs space-y-1.5"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-white truncate" title={ag.name}>
                      Agent {ag.agent_id}
                    </span>
                    <Badge variant={agentStatusBadge(ag.status)} className="text-[11px] px-1.5 py-0" title={ag.status}>
                      {humanLabel(ag.status)}
                    </Badge>
                  </div>
                  <p className="text-[11px] text-purple-300/80 truncate">{ag.name.replace(/^Agent \d+: /, '')}</p>
                  <div className="flex items-center justify-between text-[11px] text-purple-400/60 border-t border-purple-900/30 pt-1">
                    <span title={engine.title}>{engine.label}</span>
                    {engine.tokens > 0 && <span className="tabular-nums">{formatCount(engine.tokens)} tokens</span>}
                  </div>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>

      {/* Critical Blocker Alert if Critical Findings Exist */}
      {hasCriticalBlocker && (
        <Alert variant="destructive" title="Blocked by critical findings">
          {counted(criticalFindings.length, 'unresolved critical finding')} — approving requires an explicit override.
        </Alert>
      )}

      {/* Main Analysis Section: Findings & Evidence */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        {/* Findings Panel (2 columns) */}
        <div className="lg:col-span-2 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-base font-semibold text-white flex items-center gap-2">
              <span className="tabular-nums">Findings ({formatCount(findings.length)})</span>
            </h3>
          </div>

          {findings.length > 0 ? (
            findings.map((f) => {
              return (
                <Card
                  key={f.id}
                  className={[
                    'overflow-hidden transition border-l-4',
                    f.severity === 'CRITICAL'
                      ? 'border-l-red-500'
                      : f.severity === 'MAJOR'
                      ? 'border-l-warn-500'
                      : 'border-l-purple-400',
                  ].join(' ')}
                >
                  <CardHeader className="bg-purple-950/40 pb-3 border-b border-purple-900/30">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge variant={severityBadge(f.severity)} title={f.severity}>{humanLabel(f.severity)}</Badge>
                        <Badge
                          variant="outline"
                          className="text-[11px] text-purple-300 border-purple-700/60"
                          title={f.status}
                        >
                          {humanLabel(f.status)}
                        </Badge>
                        {f.state === 'STALE' && (
                          <Badge variant="warning" className="text-[11px]">Stale</Badge>
                        )}
                        <span className="text-xs font-semibold text-white">
                          {humanLabel(f.category)}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        {f.prediction && (
                          <Badge variant={outcomeBadge(f.prediction.outcome)} className="text-[11px]">
                            {f.prediction.outcome === 'ABSTAINED'
                              ? 'needs a human'
                              : `auto ${f.prediction.outcome.toLowerCase()}`}
                            {!f.prediction.calibrated && ' · uncalibrated'}
                          </Badge>
                        )}
                        <span
                          className="text-[11px] text-amber-400/90 font-medium tabular-nums"
                          title="The producing agent's self-reported confidence — a model output, not a calibrated probability."
                        >
                          agent confidence: {(f.confidence * 100).toFixed(0)}%
                        </span>
                        <Button
                          variant="outline"
                          size="sm"
                          title="Show the decision trace: assumptions, citations and rule lineage behind this finding"
                          className="h-6 gap-1 border-amber-500/40 text-[11px] font-semibold text-amber-300 hover:bg-amber-500/10 px-2"
                          onClick={() => setOpenTrace(openTrace === f.id ? null : f.id)}
                        >
                          <ShieldQuestion className="h-3 w-3" />
                          Trace
                          <ChevronDown className={`h-3 w-3 transition-transform ${openTrace === f.id ? 'rotate-180' : ''}`} />
                        </Button>
                      </div>
                    </div>
                  </CardHeader>
                  <CardContent className="pt-4 space-y-3">
                    {f.state === 'STALE' && f.retraction_reason && (
                      <div className="rounded-lg border border-warn-500/40 bg-warn-950/30 p-2.5 text-[11px] text-warn-200">
                        <span className="font-semibold text-warn-400 mr-1.5">Derivation invalidated:</span>
                        {f.retraction_reason}
                      </div>
                    )}
                    {/* Original Claimed Text */}
                    {f.original_text && (
                      <div className="rounded-lg border border-purple-800/60 bg-purple-950/60 p-2.5 text-xs">
                        <div className="mb-1 flex items-center justify-between">
                          <span className="font-medium text-purple-300/70 text-[11px] block">
                            Evaluated text
                          </span>
                          {sourceLocationLabel(f.source_location) && (
                            mediaSeekSeconds(f.source_location) !== null ? (
                              <button
                                type="button"
                                onClick={() => seekArgusMedia(mediaSeekSeconds(f.source_location) as number)}
                                title="Jump to this moment in the media player"
                                className="font-mono text-[11px] text-sakura-300 underline decoration-dotted hover:text-amber-300"
                              >
                                ▶ @ {sourceLocationLabel(f.source_location)}
                              </button>
                            ) : (
                              <span className="font-mono text-[11px] text-sakura-300">
                                @ {sourceLocationLabel(f.source_location)}
                              </span>
                            )
                          )}
                        </div>
                        <p className="font-mono text-purple-100 italic font-medium">
                          &ldquo;{f.original_text}&rdquo;
                        </p>
                      </div>
                    )}

                    {/* Finding Explanation */}
                    <div>
                      <p className="text-xs leading-relaxed text-purple-200">
                        {f.explanation}
                      </p>
                      {f.resolution_note && (
                        <p className="mt-1 text-[11px] text-amber-400/80 italic">
                          Adjudication note: {f.resolution_note}
                        </p>
                      )}
                    </div>

                    {/* Traceable Evidence References */}
                    {f.evidence && f.evidence.length > 0 && (
                      <div className="rounded-xl border border-amber-500/25 bg-purple-950/50 p-3 space-y-2">
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                            <Layers className="h-3.5 w-3.5 text-amber-400" />
                            <span className="tabular-nums">Evidence ({formatCount(f.evidence.length)})</span>
                          </div>
                        </div>
                        {f.evidence.map((ev, i) => (
                          <div
                            key={ev.id}
                            role="button"
                            tabIndex={0}
                            aria-label="Open the proof trace for this finding"
                            title="Click to open this finding's proof trace"
                            onClick={() => setOpenTrace(f.id)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') setOpenTrace(f.id);
                            }}
                            className="cursor-pointer rounded-lg text-xs text-purple-200 border-t border-purple-800/40 pt-2 space-y-1 hover:bg-purple-900/30 transition"
                          >
                            <div className="flex items-center justify-between">
                              <span className="flex items-center gap-1.5 font-semibold text-xs">
                                <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full border border-amber-500/50 bg-amber-500/10 px-1 font-mono text-[11px] text-amber-300">
                                  {i + 1}
                                </span>
                                <Badge
                                  variant={ev.relation === 'CONTRADICTS' ? 'destructive' : 'success'}
                                  className="text-[11px] py-0 px-1 ml-1"
                                  title={ev.relation}
                                >
                                  {humanLabel(ev.relation)}
                                </Badge>
                              </span>
                              {ev.knowledge_version && (
                                <span className="text-[11px] text-amber-400 font-mono">
                                  Approved v{ev.knowledge_version}
                                </span>
                              )}
                            </div>
                            <p className="italic text-purple-200/90 bg-purple-900/30 p-2 rounded-lg border border-purple-800/40 font-serif">
                              &ldquo;{ev.excerpt}&rdquo;
                            </p>
                          </div>
                        ))}
                      </div>
                    )}

                    {openTrace === f.id && (
                      <TracePanel reviewId={review.id} findingId={f.id} />
                    )}
                  </CardContent>
                </Card>
              );
            })
          ) : (
            <EmptyBlock
              icon={ShieldCheck}
              title="No violations found"
              body="No approved policy or fact was contradicted."
            />
          )}
        </div>

        {/* Suggested Corrections & Original Content (1 column) */}
        <div className="space-y-6">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle
                className="text-sm font-semibold flex items-center gap-2 text-white"
                title="Diff suggestions that resolve the violations while preserving creator intent."
              >
                <Check className="h-4 w-4 text-amber-400" />
                Suggested corrections
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3.5">
              {corrections.length > 0 ? (
                corrections.map((c) => (
                  <div
                    key={c.id}
                    className="rounded-xl border border-purple-800/60 bg-purple-950/40 p-3 text-xs space-y-2"
                  >
                    <div>
                      <span className="text-[11px] font-medium text-red-400">Original</span>
                      <p className="line-through text-red-300/80 font-mono mt-0.5 text-[11px]">{c.original_text}</p>
                    </div>

                    <div>
                      <span className="text-[11px] font-medium text-emerald-400">Suggested</span>
                      <p className="text-emerald-300 font-semibold font-mono mt-0.5 text-[11px]">{c.suggested_text}</p>
                    </div>

                    <p className="text-[11px] text-purple-300/70 italic">{c.explanation}</p>

                    <div className="flex items-center justify-between border-t border-purple-900/40 pt-2">
                      <Badge variant={c.status === 'ACCEPTED' ? 'success' : c.status === 'REJECTED' ? 'destructive' : 'secondary'} className="text-[11px] py-0" title={c.status}>
                        {humanLabel(c.status)}
                      </Badge>

                      {c.status === 'PENDING' && (
                        <div className="flex items-center gap-1.5">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => handleCorrectionDecision(c.id, false)}
                            isLoading={actionLoading === c.id}
                            className="h-6 text-[11px] px-2 text-red-400 border-red-500/40 hover:bg-red-500/10"
                          >
                            Reject
                          </Button>
                          <Button
                            size="sm"
                            onClick={() => handleCorrectionDecision(c.id, true)}
                            isLoading={actionLoading === c.id}
                            className="h-6 text-[11px] px-2 font-bold"
                          >
                            Accept
                          </Button>
                        </div>
                      )}
                    </div>
                  </div>
                ))
              ) : (
                <p className="text-xs text-purple-300/60 text-center py-3">
                  No corrections suggested.
                </p>
              )}
            </CardContent>
          </Card>

          {/* Constraint-based minimal repair engine */}
          <RepairCard
            reviewId={reviewId}
            reviewStatus={review.status}
            onApply={(repairedText) => {
              setEditedText(repairedText);
              setRerunModalOpen(true);
            }}
          />

          {/* Media player + timestamped transcript for VIDEO/AUDIO submissions */}
          <MediaEvidence content={content} />

          {/* Submitted Raw Content Viewer */}
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-xs font-semibold text-purple-300/80">
                Submitted content
              </CardTitle>
            </CardHeader>
            <CardContent>
              <div className="max-h-64 overflow-y-auto rounded-xl bg-purple-950/70 border border-purple-900/50 p-3 font-mono text-xs text-purple-100 whitespace-pre-wrap leading-relaxed">
                {content.raw_text || 'Nothing to show yet — the text is filled in when the intake agent reads the file.'}
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Human Decision Modal */}
      <Dialog
        open={decisionModalOpen}
        onClose={() => setDecisionModalOpen(false)}
        title="Record decision"
        description="Appended to the audit trail with SHA-256 provenance."
      >
        <div className="space-y-4 pt-2">
          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Decision
            </label>
            <div className="grid grid-cols-3 gap-2">
              {(['APPROVE', 'REQUEST_CHANGES', 'REJECT'] as Decision[]).map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setSelectedDecision(d)}
                  className={[
                    'rounded-xl border p-2.5 text-center text-xs font-bold transition',
                    selectedDecision === d
                      ? 'border-amber-400 bg-amber-500/20 text-white shadow-gold-sm'
                      : 'border-purple-800/60 bg-purple-950/40 text-purple-300 hover:bg-purple-900/50',
                  ].join(' ')}
                >
                  {humanLabel(d)}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Rationale
            </label>
            <Textarea
              value={decisionReason}
              onChange={(e) => setDecisionReason(e.target.value)}
              placeholder="Why you decided this"
              rows={3}
            />
          </div>

          {selectedDecision === 'APPROVE' && hasCriticalBlocker && (
            <div className="rounded-xl border border-red-500/40 bg-red-950/50 p-3 text-xs text-red-200 space-y-2">
              <p className="font-semibold flex items-center gap-1.5 text-red-300">
                <AlertTriangle className="h-4 w-4 shrink-0 text-red-400" />
                Override required
              </p>
              <p className="text-[11px] leading-relaxed">
                {formatCount(criticalFindings.length)} critical findings are unresolved; approving without fixing them needs this confirmation and a written rationale.
              </p>
              <label className="flex items-center gap-2 cursor-pointer font-medium mt-1 text-xs">
                <input
                  type="checkbox"
                  checked={overrideCritical}
                  onChange={(e) => setOverrideCritical(e.target.checked)}
                  className="rounded text-amber-500 focus:ring-amber-400"
                />
                I take responsibility for this override
              </label>
            </div>
          )}

          <div className="flex justify-end gap-2 pt-4 border-t border-purple-900/30">
            <Button
              variant="outline"
              onClick={() => setDecisionModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              onClick={handleDecisionSubmit}
              isLoading={decisionSubmitting}
              className="font-semibold"
            >
              Record decision
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Edit & Re-run Modal */}
      <Dialog
        open={rerunModalOpen}
        onClose={() => setRerunModalOpen(false)}
        title="Edit & re-run"
        description="Creates a new content version and re-runs the seven agents."
      >
        <div className="space-y-4 pt-2">
          <div>
            <label className="block text-xs font-medium text-purple-200 mb-1">
              Content
            </label>
            <Textarea
              value={editedText}
              onChange={(e) => setEditedText(e.target.value)}
              rows={8}
              className="font-mono text-xs leading-relaxed"
            />
          </div>

          <div className="flex justify-end gap-2 pt-4 border-t border-purple-900/30">
            <Button
              variant="outline"
              onClick={() => setRerunModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              onClick={handleRerun}
              isLoading={rerunSubmitting}
              className="font-semibold"
            >
              Start re-run
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}

interface CanonicalBlock {
  block_id: string;
  kind: string;
  text: string;
  location?: { region?: { t_start?: number; t_end?: number; t?: number } };
}

/** What each kind of media block is, in the words a reviewer would use for it. */
const BLOCK_KIND_LABELS: Record<string, string> = {
  frame_ocr: 'On-screen text',
  vlm_caption: 'Scene description',
  transcript: 'Spoken',
};

function MediaEvidence({ content }: { content: ReviewDetail['content'] }) {
  const canonical = content.canonical as Record<string, unknown> | null;
  const mediaFileId = (canonical?.metadata as Record<string, unknown> | undefined)?.media_file_id as
    | string
    | undefined;
  const isMedia = content.input_type === 'VIDEO' || content.input_type === 'AUDIO';
  const [url, setUrl] = useState<string | null>(null);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [activeT, setActiveT] = useState<number | null>(null);

  useEffect(() => {
    if (!mediaFileId) return;
    let cancelled = false;
    getFileUrl(mediaFileId)
      .then((r) => !cancelled && setUrl(r.url))
      .catch((err) => !cancelled && setUrlError(err.message));
    return () => {
      cancelled = true;
    };
  }, [mediaFileId]);

  if (!isMedia) return null;

  const blocks = ((canonical?.blocks as CanonicalBlock[] | undefined) ?? []);
  const warnings = (canonical?.warnings as string[] | undefined) ?? [];
  const segments = blocks.filter((b) => b.kind === 'transcript');
  const frameBlocks = blocks.filter((b) => b.kind === 'frame_ocr' || b.kind === 'vlm_caption');
  const seek = (t: number) => {
    setActiveT(t);
    seekArgusMedia(t);
  };

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-xs font-semibold text-purple-300/80 flex items-center gap-2">
          <Video className="h-3.5 w-3.5 text-amber-400" />
          Media evidence ({humanLabel(content.input_type)})
        </CardTitle>
        <CardDescription className="text-[11px] text-purple-300/60">
          Click a segment or frame note to seek the player to it.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {!mediaFileId ? (
          <p className="text-[11px] text-purple-300/60">
            No playable media on this review.
          </p>
        ) : url ? (
          content.input_type === 'VIDEO' ? (
            <video
              id="argus-media-el"
              src={url}
              controls
              className="max-h-[420px] w-full rounded-xl border border-purple-800/60 bg-black"
            />
          ) : (
            <audio id="argus-media-el" src={url} controls className="w-full" />
          )
        ) : (
          <p className="text-[11px] text-purple-300/60">{urlError ?? 'Loading media…'}</p>
        )}

        {warnings.length > 0 && (
          <div className="rounded-lg border border-warn-500/40 bg-warn-950/30 p-2.5 space-y-1">
            <span className="text-[11px] font-semibold text-warn-400">Extraction warnings</span>
            {warnings.map((w, i) => (
              <p key={i} className="text-[11px] text-warn-200">• {w}</p>
            ))}
          </div>
        )}

        {segments.length > 0 && (
          <div className="space-y-1.5">
            <span className="text-[11px] font-semibold text-amber-400/80 tabular-nums">
              Transcript ({formatCount(segments.length)})
            </span>
            {segments.map((s) => {
              const t = s.location?.region?.t_start ?? 0;
              return (
                <button
                  key={s.block_id}
                  type="button"
                  onClick={() => seek(t)}
                  className={[
                    'flex w-full items-start gap-2 rounded-lg border p-2 text-left text-xs transition',
                    activeT === t
                      ? 'border-amber-400/60 bg-amber-500/10 text-white'
                      : 'border-purple-800/50 bg-purple-950/40 text-purple-100 hover:border-amber-500/40',
                  ].join(' ')}
                >
                  <span className="font-mono text-[11px] text-amber-300 shrink-0 pt-0.5 tabular-nums">
                    {fmtTimestamp(t)}–{fmtTimestamp(s.location?.region?.t_end ?? t)}
                  </span>
                  <span>{s.text}</span>
                </button>
              );
            })}
          </div>
        )}

        {frameBlocks.length > 0 && (
          <div className="space-y-1.5">
            <span className="text-[11px] font-semibold text-amber-400/80 tabular-nums">
              Frames ({formatCount(frameBlocks.length)})
            </span>
            {frameBlocks.map((b) => {
              const t = b.location?.region?.t ?? 0;
              return (
                <button
                  key={b.block_id}
                  type="button"
                  onClick={() => seek(t)}
                  className="flex w-full items-start gap-2 rounded-lg border border-purple-800/50 bg-purple-950/40 p-2 text-left text-xs text-purple-100 transition hover:border-amber-500/40"
                >
                  <span className="font-mono text-[11px] text-sakura-300 shrink-0 pt-0.5 tabular-nums">
                    ▶ {fmtTimestamp(t)}
                  </span>
                  <span className="line-clamp-3">
                    <span className="mr-1 text-[11px] text-purple-400">{BLOCK_KIND_LABELS[b.kind] || humanLabel(b.kind)}:</span>
                    {b.text}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {segments.length === 0 && frameBlocks.length === 0 && (
          <p className="text-[11px] text-purple-300/60">
            Extraction produced no transcript or frame text — nothing was invented.
          </p>
        )}
      </CardContent>
    </Card>
  );
}
