'use client';

export const dynamic = 'force-dynamic';

import React from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth';
import {
  getDashboardSummary,
  getRecurringIssues,
  getBrandProfile,
} from '@/lib/api';
import type { AgentHealth, DashboardSummary, RecurringIssue } from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { absoluteTime, counted, humanLabel, isModelName, relativeTime, reviewStatusLabel, formatCount } from '@/lib/format';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorBlock, StaleBanner } from '@/components/ui/state-block';
import { LoadingSpinner } from '@/components/ui/spinner';
import { agentStatusBadge, decisionBadge, riskBadge } from '@/lib/colors';
import { CalibrationPanel } from '@/components/dashboard/calibration-panel';
import {
  ShieldAlert,
  FileCheck,
  FilePlus,
  ArrowRight,
  TrendingUp,
  Clock,
  Layers,
  Activity,
  CircleSlash,
} from 'lucide-react';

const RUNNING_STATES = ['QUEUED', 'EXTRACTING', 'LOADING_KNOWLEDGE', 'ANALYZING', 'RESOLVING', 'CORRECTING'];

interface DashboardData {
  summary: DashboardSummary;
  issues: RecurringIssue[];
  profile: import('@/lib/types').BrandProfile | null;
}

/** What one agent's last recorded run says about itself. `provider_outcome` is the difference
 *  between "the model answered", "the model failed and the rules stood in" and "no model was
 *  needed" — three things a green tick used to blur together. */
function AgentRow({ agent }: { agent: AgentHealth }) {
  const contributed =
    agent.provider_outcome === 'answered'
      ? `model answered${isModelName(agent.model) ? ` · ${agent.model}` : ''}`
      : agent.provider_outcome === 'failed'
        ? 'model failed; deterministic rules used'
        : 'no model call at this stage';
  return (
    <div className="flex items-start justify-between gap-3 rounded-lg border border-white/10 bg-white/[0.02] p-2.5">
      <div className="min-w-0">
        <p className="text-xs font-semibold text-white">
          Agent {agent.agent_id} · {humanLabel(agent.name)}
        </p>
        {agent.status !== 'NEVER_RAN' && (
          <p className="mt-0.5 text-[11px] leading-snug text-purple-300/70">
            {contributed}
            {agent.ran_at && (
              <>
                {' · '}
                {agent.review_id ? (
                  <Link
                    href={`/reviews/${agent.review_id}`}
                    className="underline decoration-white/20 underline-offset-2 hover:text-amber-300"
                    title={`Latest run ${absoluteTime(agent.ran_at)} — open that review`}
                  >
                    <span className="tabular-nums">{relativeTime(agent.ran_at)}</span>
                  </Link>
                ) : (
                  <>
                    ran{' '}
                    <span className="tabular-nums" title={absoluteTime(agent.ran_at)}>
                      {relativeTime(agent.ran_at)}
                    </span>
                  </>
                )}
              </>
            )}
          </p>
        )}
        {agent.error && <p className="mt-0.5 truncate text-[11px] text-red-300/80" title={agent.error}>{agent.error}</p>}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1">
        <Badge variant={agentStatusBadge(agent.status)} className="text-[11px]">
          {humanLabel(agent.status)}
        </Badge>
        <span
          className={`h-2 w-2 rounded-full ${
            agent.status === 'SUCCESS'
              ? 'bg-emerald-400'
              : agent.status === 'RUNNING'
                ? 'bg-amber-400'
                : agent.status === 'FAILED'
                  ? 'bg-red-400'
                  : 'bg-white/20'
          }`}
          title="Status from the most recent recorded run, not a live probe"
          aria-hidden="true"
        />
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const { currentOrg } = useAuth();

  const data = useResource<DashboardData>(
    () =>
      Promise.all([
        getDashboardSummary(),
        getRecurringIssues(),
        // The brand profile is decoration on this screen; its own screen reports its own failure.
        getBrandProfile().catch(() => null),
      ]).then(([sumData, issData, profData]) => ({ summary: sumData, issues: issData, profile: profData })),
    {
      deps: [currentOrg?.id],
      pollMs: 10000,
      pollWhile: (d) => RUNNING_STATES.some((s) => (d.summary.reviews_by_status[s] || 0) > 0),
    }
  );

  if (data.isLoading && !data.data) {
    return (
      <div className="flex h-96 items-center justify-center">
        <LoadingSpinner size="lg" className="text-amber-400" />
      </div>
    );
  }

  if (!data.data) {
    return (
      <ErrorBlock
        error={data.error ?? new Error('The workspace overview could not be read.')}
        onRetry={data.refetch}
        title="This workspace's numbers could not be loaded"
      />
    );
  }

  const { summary, issues, profile } = data.data;
  const awaitingCount = summary.awaiting_human_review || 0;
  const impactCount = summary.open_impact_events || 0;
  const pendingKnowledge = summary.pending_knowledge_items || 0;
  const totalContent = summary.total_content_items || 0;
  const pendingAbstentions = summary.abstentions?.pending || 0;
  const agents: AgentHealth[] = summary.agents || [];
  const approvedRules = summary.knowledge_by_status?.APPROVED || 0;
  const totalReviews = Object.values(summary.reviews_by_status || {}).reduce((a, b) => a + b, 0);

  return (
    <div className="space-y-6">
      {data.isStale && <StaleBanner onRetry={data.refetch} />}
      {/* Workspace Banner */}
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between border-b border-purple-900/40 pb-5">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-extrabold tracking-tight gold-gradient-text">
              {currentOrg?.name || 'This workspace'}
            </h1>
            {agents.length > 0 && <Badge variant="default" className="text-[11px]">{formatCount(agents.length)} agents</Badge>}
          </div>
          {profile?.description && (
            <p className="mt-1 max-w-prose text-xs text-purple-200/70">{profile.description}</p>
          )}
          {profile?.colors && profile.colors.length > 0 && (
            <div className="mt-2 flex items-center gap-2">
              <span className="text-[11px] font-medium text-purple-300/80">Brand palette</span>
              <div className="flex items-center gap-1.5">
                {profile.colors.map((c, i) => (
                  <span
                    key={i}
                    className="h-4 w-4 rounded-full border border-amber-500/40"
                    style={{ backgroundColor: c }}
                    title={c}
                  />
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="flex items-center gap-3">
          <Link href="/reviews/new">
            <Button className="gap-2">
              <FilePlus className="h-4 w-4" />
              Review content
            </Button>
          </Link>
        </div>
      </div>

      {/* Workspace data vs. bring your own content */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {/* Left: the seeded workspace, counted from the database rather than asserted */}
        <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
          <div className="mb-1 flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-white">This workspace</h3>
            {pendingKnowledge > 0 && (
              <Badge variant="warning" className="text-[11px] tabular-nums">
                {counted(pendingKnowledge, 'rule')} pending
              </Badge>
            )}
          </div>
          <p className="text-xs leading-snug text-purple-200/70 tabular-nums">
            {counted(approvedRules, 'approved rule')} · {counted(totalReviews, 'review')}
            {impactCount > 0 ? ` · ${counted(impactCount, 'open change-impact event')}` : ''}.{' '}
            {approvedRules + totalReviews + pendingKnowledge === 0
              ? // A workspace registered five seconds ago has no history, and telling its owner the
                // figures "come from a demonstration set" would be describing data that isn't there.
                'Nothing has landed here yet.'
              : 'May include seeded history as well as your team’s work.'}
          </p>
          <div className="mt-3 flex items-center gap-2">
            <Link href="/reviews">
              <Button variant="outline" size="sm" className="text-xs">
                Reviews
              </Button>
            </Link>
            <Link href="/impact">
              <Button variant="outline" size="sm" className="text-xs">
                Impact
              </Button>
            </Link>
          </div>
        </div>

        <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
          <div className="mb-1 flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-white">Bring your own content</h3>
            <Badge variant="warning" className="text-[11px]">Runs on submit</Badge>
          </div>
          <p className="text-xs leading-snug text-purple-200/70">
            Text, .eml, images, documents or URLs — same seven stages, same calibrated thresholds.
          </p>
          <div className="mt-3 flex items-center gap-2">
            <Link href="/reviews/new">
              <Button size="sm" className="text-xs">
                New review <ArrowRight className="ml-1 h-3.5 w-3.5" />
              </Button>
            </Link>
            <Link href="/knowledge">
              <Button variant="outline" size="sm" className="text-xs">
                Add rule
              </Button>
            </Link>
          </div>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        {/* Awaiting Review */}
        <Card className="border-l-4 border-l-amber-500">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-semibold text-purple-300/80">
              Awaiting decision
            </CardTitle>
            <Clock className="h-4 w-4 text-amber-400" />
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-extrabold text-amber-400 tabular-nums">{formatCount(awaitingCount)}</div>
            <p className="mt-1 text-xs text-purple-200/60 tabular-nums">
              reviews{pendingAbstentions > 0 && (
                <span className="text-warn-300/80"> · {formatCount(pendingAbstentions)} abstained</span>
              )}
            </p>
          </CardContent>
        </Card>

        {/* Change Impact Alerts */}
        <Card className="border-l-4 border-l-red-500">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-semibold text-purple-300/80">
              Change impact
            </CardTitle>
            <ShieldAlert className="h-4 w-4 text-red-400" />
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-extrabold text-red-400 tabular-nums">{formatCount(impactCount)}</div>
            <p className="mt-1 text-xs text-purple-200/60">open events</p>
          </CardContent>
        </Card>

        {/* Pending Knowledge Items */}
        <Card className="border-l-4 border-l-warn-500">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-semibold text-purple-300/80">
              Pending rules
            </CardTitle>
            <Layers className="h-4 w-4 text-warn-400" />
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-extrabold text-warn-300 tabular-nums">{formatCount(pendingKnowledge)}</div>
            <p className="mt-1 text-xs text-purple-200/60">awaiting approval</p>
          </CardContent>
        </Card>

        {/* Total Content Items */}
        <Card className="border-l-4 border-l-emerald-500">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-semibold text-purple-300/80">
              Content reviewed
            </CardTitle>
            <FileCheck className="h-4 w-4 text-emerald-400" />
          </CardHeader>
          <CardContent>
            <div className="text-3xl font-extrabold text-emerald-400 tabular-nums">{formatCount(totalContent)}</div>
            <p className="mt-1 text-xs text-purple-200/60">items</p>
          </CardContent>
        </Card>

        {/* Human abstentions */}
        <Card className="border-l-4 border-l-warn-500">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-semibold text-purple-300/80">
              Argus abstained
            </CardTitle>
            <CircleSlash className="h-4 w-4 text-warn-400" />
          </CardHeader>
          <CardContent>
            <div
              className="text-3xl font-extrabold text-warn-300 tabular-nums"
              title="conclusions withheld because reliability was not demonstrated for them"
            >
              {formatCount(pendingAbstentions)}
            </div>
            <p className="mt-1 text-xs text-purple-200/60">
              unresolved ·{' '}
              <Link href="/reviews?filter=ABSTAIN" className="text-amber-400 hover:text-amber-300 underline">
                open queue
              </Link>
            </p>
          </CardContent>
        </Card>
      </div>

      <CalibrationPanel />

      {/* Grid: Recent Reviews & Swarm Health */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        {/* Recent Content Reviews Table */}
        <div className="lg:col-span-2">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <CardTitle>Recent reviews</CardTitle>
              <Link href="/reviews">
                <Button variant="ghost" size="sm" className="gap-1 text-xs text-amber-400 hover:text-amber-300">
                  View all <ArrowRight className="h-3 w-3" />
                </Button>
              </Link>
            </CardHeader>
            <CardContent>
              {summary.recent_reviews.length > 0 ? (
                <div className="divide-y divide-purple-900/30">
                  {summary.recent_reviews.map((r) => {
                    return (
                      <div
                        key={r.id}
                        className="flex items-center justify-between py-3 hover:bg-purple-900/20 rounded-lg px-2 transition"
                      >
                        <div className="space-y-1">
                          <Link
                            href={`/reviews/${r.id}`}
                            className="font-medium text-white hover:text-amber-300 transition"
                          >
                            {r.title}
                          </Link>
                          <div className="flex items-center gap-2 text-xs text-purple-300/60">
                            <span title={r.status}>{reviewStatusLabel(r.status)}</span>
                            <span>•</span>
                            <span title={absoluteTime(r.created_at)}>
                              submitted {relativeTime(r.created_at)}
                            </span>
                          </div>
                        </div>

                        <div className="flex items-center gap-2.5">
                          {r.risk && (
                            <Badge variant={riskBadge(r.risk)}>
                              {humanLabel(r.risk)}
                            </Badge>
                          )}
                          {r.decision && (
                            <Badge variant={decisionBadge(r.decision)}>
                              {humanLabel(r.decision)}
                            </Badge>
                          )}
                          <Link href={`/reviews/${r.id}`}>
                            <Button variant="outline" size="sm">
                              Inspect
                            </Button>
                          </Link>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="py-6 text-center text-xs text-purple-300/60">
                  No reviews yet.{' '}
                  <Link href="/reviews/new" className="text-amber-400 underline">
                    Submit content
                  </Link>
                  .
                </p>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Per-agent status, read off the recorded runs */}
        <div>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-amber-400" />
                Agent health
              </CardTitle>
              <CardDescription>
                Newest recorded run per stage, not a live probe.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2.5">
              {agents.length === 0 ? (
                <p className="rounded-lg border border-dashed border-white/15 px-3 py-3 text-[11px] leading-snug text-purple-300/60">
                  No recorded runs yet.{' '}
                  <Link href="/reviews/new" className="text-amber-400 underline">
                    Submit content
                  </Link>{' '}
                  to populate this list.
                </p>
              ) : (
                agents.map((agent) => <AgentRow key={agent.agent_id} agent={agent} />)
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Recurring Issues Section */}
      {issues.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <TrendingUp className="h-4 w-4 text-amber-400" />
              Recurring violations
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {issues.slice(0, 6).map((iss, idx) => (
                <div
                  key={idx}
                  className="rounded-xl border border-white/10 bg-white/[0.02] p-3"
                >
                  <div className="flex items-center justify-between mb-2">
                    <Badge variant="warning" className="text-[11px]">
                      {humanLabel(iss.category)}
                    </Badge>
                    <span className="text-xs font-bold text-amber-400 tabular-nums">
                      {formatCount(iss.occurrences)} {iss.occurrences === 1 ? 'hit' : 'hits'}
                    </span>
                  </div>
                  <p className="text-xs font-medium text-white italic line-clamp-2">
                    &ldquo;{iss.text}&rdquo;
                  </p>
                  <p className="mt-1 text-[11px] text-purple-300/60 tabular-nums">
                    in {formatCount(iss.reviews_affected)} {iss.reviews_affected === 1 ? 'review' : 'reviews'}
                  </p>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
