'use client';

export const dynamic = 'force-dynamic';

import React, { useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '@/lib/auth';
import { listReviews } from '@/lib/api';
import type { ReviewListItem } from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { absoluteTime, engineLabel, engineNote, formatCount, humanLabel, identifierLabel, relativeTime, reviewStatusLabel } from '@/lib/format';
import { Card, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyBlock, SkeletonBlock, StateBlock } from '@/components/ui/state-block';
import { automatedDecisionBadge, decisionBadge, reviewStatusAccent, riskBadge } from '@/lib/colors';
import {
  FileCheck2,
  FilePlus,
  Search,
  FileText,
  Image as ImageIcon,
  FileSpreadsheet,
  Mail,
  Video,
  Mic,
} from 'lucide-react';

/** A review in one of these states has a worker running on the server, so the list follows it. */
const RUNNING_STATES = ['QUEUED', 'EXTRACTING', 'LOADING_KNOWLEDGE', 'ANALYZING', 'RESOLVING', 'CORRECTING'];

/** Chip names, with the wording the "nothing matches this view" line reuses. */
const FILTERS: { key: string; label: string; phrase: string; title?: string }[] = [
  { key: 'ALL', label: 'All', phrase: 'hidden by this filter' },
  { key: 'ABSTAIN', label: 'Needs a human', phrase: 'awaiting a human', title: 'Holds a conclusion Argus refused to automate' },
  { key: 'AWAITING', label: 'Awaiting review', phrase: 'awaiting a reviewer' },
  { key: 'COMPLETED', label: 'Completed', phrase: 'completed' },
  { key: 'FAILED', label: 'Failed', phrase: 'failed' },
];

function chipPhrase(status: string): string {
  return FILTERS.find((f) => f.key === status)?.phrase || status.toLowerCase();
}

function ModalityTag({ type }: { type: string }) {
  const Icon =
    type === 'IMAGE'
      ? ImageIcon
      : type === 'DOCUMENT'
      ? FileSpreadsheet
      : type === 'EMAIL'
      ? Mail
      : type === 'VIDEO'
      ? Video
      : type === 'AUDIO'
      ? Mic
      : FileText;

  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 text-[11px] text-white/70">
      <Icon className="h-3 w-3 text-sakura-400" />
      {humanLabel(type)}
    </span>
  );
}

function ReviewsTable({ rows }: { rows: ReviewListItem[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead className="border-b border-white/10 text-[11px] font-semibold uppercase tracking-wide text-white/45">
          <tr>
            <th className="py-2 pl-1 pr-4">Title</th>
            <th className="px-3 py-2">Format</th>
            <th className="px-3 py-2">Channel</th>
            <th className="px-3 py-2">Status</th>
            <th className="px-3 py-2">Risk</th>
            <th className="px-3 py-2">Decision</th>
            <th className="px-3 py-2">Submitted</th>
            <th className="py-2 pl-3 pr-1 text-right">Actions</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.06] text-white/75">
          {rows.map((r) => {
            const accent = reviewStatusAccent(r.status);
            return (
              <tr key={r.id} className="transition hover:bg-white/[0.03]">
                <td className="max-w-xs py-2.5 pl-1 pr-4">
                  <Link
                    href={`/reviews/${r.id}`}
                    className="font-semibold text-white transition hover:text-sakura-300"
                  >
                    {r.title}
                  </Link>
                  <span className="ml-1.5 text-[11px] text-white/40">v{r.version}</span>
                  {r.status === 'COMPLETED' || r.status === 'AWAITING_REVIEW' ? (
                    <p className="text-[11px] text-white/40" title={engineNote(r.ai_mode)}>
                      {engineLabel(r.ai_mode)}
                    </p>
                  ) : null}
                </td>
                <td className="px-3 py-2.5">
                  <ModalityTag type={r.input_type} />
                </td>
                <td className="whitespace-nowrap px-3 py-2.5">{r.channel ? identifierLabel(r.channel) : 'General'}</td>
                <td className="whitespace-nowrap px-3 py-2.5">
                  <span
                    title={r.status}
                    className={`inline-flex rounded-full border px-2 py-0.5 text-[11px] font-medium ${accent.text} ${accent.border}`}
                  >
                    {reviewStatusLabel(r.status)}
                  </span>
                </td>
                <td className="px-3 py-2.5">
                  {r.risk ? (
                    <Badge variant={riskBadge(r.risk)} className="text-[11px]">
                      {humanLabel(r.risk)}
                    </Badge>
                  ) : (
                    <span className="text-white/35">—</span>
                  )}
                </td>
                <td className="px-3 py-2.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {r.decision ? (
                      <Badge variant={decisionBadge(r.decision)} className="text-[11px]">
                        {humanLabel(r.decision)}
                      </Badge>
                    ) : (
                      <span className="text-[11px] text-white/35">No decision</span>
                    )}
                    {r.automated_decision && (
                      <Badge variant={automatedDecisionBadge(r.automated_decision)} className="text-[11px]">
                        auto: {humanLabel(r.automated_decision)}
                      </Badge>
                    )}
                    {r.pending_abstentions > 0 && (
                      <Badge
                        variant="warning"
                        className="text-[11px]"
                        title="Argus refused to automate these; a reviewer must decide."
                      >
                        {formatCount(r.pending_abstentions)} for a human
                      </Badge>
                    )}
                  </div>
                </td>
                <td className="whitespace-nowrap px-3 py-2.5 tabular-nums text-white/55">
                  <span title={`Submitted ${absoluteTime(r.created_at)}`}>{relativeTime(r.created_at)}</span>
                </td>
                <td className="py-2.5 pl-3 pr-1 text-right">
                  <Link href={`/reviews/${r.id}`}>
                    <Button variant="ghost" size="sm" className="h-7 text-xs">
                      Inspect
                    </Button>
                  </Link>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ReviewsListPageInner() {
  const { currentOrg } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [filterStatus, setFilterStatus] = useState<string>(searchParams.get('filter') || 'ALL');
  const [search, setSearch] = useState('');

  const reviews = useResource(() => listReviews(), {
    deps: [currentOrg?.id],
    pollMs: 5000,
    pollWhile: (rows) => rows.some((r) => RUNNING_STATES.includes(r.status)),
  });
  const data = reviews.data || [];

  /** The chip is this page's state, so it goes in the URL: a refresh, a back gesture or a pasted
   *  "here is the abstention queue" link then lands on the same view. */
  const selectFilter = (next: string) => {
    setFilterStatus(next);
    const params = new URLSearchParams(searchParams?.toString() || '');
    if (next === 'ALL') params.delete('filter');
    else params.set('filter', next);
    const q = params.toString();
    router.replace(q ? `/reviews?${q}` : '/reviews', { scroll: false });
  };

  const filtered = data.filter((r) => {
    if (filterStatus === 'AWAITING' && r.status !== 'AWAITING_REVIEW') return false;
    if (filterStatus === 'ABSTAIN' && r.pending_abstentions === 0) return false;
    if (filterStatus === 'COMPLETED' && r.status !== 'COMPLETED') return false;
    if (filterStatus === 'FAILED' && r.status !== 'FAILED') return false;
    if (search && !r.title.toLowerCase().includes(search.toLowerCase())) return false;
    return true;
  });
  const abstaining = data.filter((r) => r.pending_abstentions > 0).length;
  const counts: Record<string, number> = {
    ALL: data.length,
    ABSTAIN: abstaining,
    AWAITING: data.filter((r) => r.status === 'AWAITING_REVIEW').length,
    COMPLETED: data.filter((r) => r.status === 'COMPLETED').length,
    FAILED: data.filter((r) => r.status === 'FAILED').length,
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-4 border-b border-white/10 pb-3">
        <h1 className="text-xl font-bold tracking-tight text-white">Reviews</h1>
        <Link href="/reviews/new">
          <Button size="sm" className="gap-1.5">
            <FilePlus className="h-4 w-4" />
            Submit content
          </Button>
        </Link>
      </div>

      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-1.5 overflow-x-auto pb-1 sm:pb-0">
          {FILTERS.map((chip) => (
            <button
              key={chip.key}
              onClick={() => selectFilter(chip.key)}
              aria-pressed={filterStatus === chip.key}
              title={chip.title}
              className={[
                'whitespace-nowrap rounded-md border px-2.5 py-1 text-xs font-medium transition-colors',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400',
                filterStatus === chip.key
                  ? 'border-sakura-500/50 bg-sakura-500/15 text-sakura-200'
                  : 'border-white/10 bg-white/[0.03] text-white/60 hover:bg-white/[0.06] hover:text-white',
              ].join(' ')}
            >
              {chip.label}
              <span className="ml-1.5 tabular-nums text-white/45">{formatCount(counts[chip.key])}</span>
            </button>
          ))}
        </div>

        <div className="relative w-full sm:w-56">
          <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-white/40" aria-hidden="true" />
          <input
            type="text"
            aria-label="Search reviews by title"
            placeholder="Search titles…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full rounded-md border border-white/10 bg-white/[0.04] py-1 pl-8 pr-3 text-xs text-white placeholder-white/35 focus:border-sakura-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
          />
        </div>
      </div>

      <Card>
        <CardContent className="p-4">
          <StateBlock
            resource={reviews}
            skeletonRows={4}
            errorTitle="Reviews could not be loaded"
            emptyTitle="No reviews yet"
            emptyAction={
              <Link href="/reviews/new">
                <Button size="sm" className="gap-1.5">
                  <FilePlus className="h-3.5 w-3.5" /> Submit content
                </Button>
              </Link>
            }
          >
            {() =>
              filtered.length === 0 ? (
                <EmptyBlock
                  icon={FileCheck2}
                  title="No review matches this view"
                  body={
                    search
                      ? `Nothing is titled “${search}”.`
                      : `${formatCount(data.length)} in this workspace, none ${chipPhrase(filterStatus)}.`
                  }
                  action={
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setSearch('');
                        selectFilter('ALL');
                      }}
                    >
                      Show all reviews
                    </Button>
                  }
                />
              ) : (
                <ReviewsTable rows={filtered} />
              )
            }
          </StateBlock>
        </CardContent>
      </Card>
    </div>
  );
}

export default function ReviewsListPage() {
  return (
    <React.Suspense fallback={<SkeletonBlock rows={4} />}>
      <ReviewsListPageInner />
    </React.Suspense>
  );
}
