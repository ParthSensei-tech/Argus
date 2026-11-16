'use client';

import React, { useState } from 'react';
import { useAuth } from '@/lib/auth';
import { ApiError, addEvaluationExample, listEvaluationExamples, patchEvaluationExample } from '@/lib/api';
import type { EvaluationExample } from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { StateBlock } from '@/components/ui/state-block';
import { Textarea } from '@/components/ui/textarea';
import { useToast } from '@/components/ui/toast';
import { absoluteTime, humanLabel, relativeTime, formatCount } from '@/lib/format';
import { Beaker, BookMarked, Plus, UserCheck } from 'lucide-react';

const CATEGORIES = [
  'FACTUAL_CLAIM',
  'BRAND_POLICY',
  'TONE_TERMINOLOGY',
  'VISUAL_IDENTITY',
  'ACCESSIBILITY',
  'CONFLICT',
];

const GOLD_LABELS = [
  { value: 'VIOLATION', label: 'Violation' },
  { value: 'CLEARED', label: 'Not a violation' },
  { value: 'AMBIGUOUS', label: 'Ambiguous' },
  { value: 'INSUFFICIENT_EVIDENCE', label: 'Insufficient evidence' },
];

const EMPTY_FORM = {
  category: 'FACTUAL_CLAIM',
  predicted_label: 'VIOLATION',
  gold_label: 'VIOLATION',
  text: '',
  notes: '',
  confidence: '0.8',
  supporting: '1',
  contradicting: '0',
  unvalidated_citation: '0',
  scope_matched: 'true',
  stale: 'false',
};

/** The stored `text` of a case is provenance, not copy: for a reviewer resolution it is the raw
 *  finding status, for a demonstration row a synthetic description. What a case actually *is* lives
 *  in `features`, and those are exactly the inputs the score was derived from, so the row states
 *  them and keeps the original text in the tooltip. */
function caseShape(features: Record<string, unknown>): string | null {
  const number = (key: string) => (typeof features[key] === 'number' ? (features[key] as number) : null);
  const parts: string[] = [];
  const status = typeof features.status === 'string' && features.status ? features.status : null;
  if (status) parts.push(humanLabel(status));
  const confidence = number('confidence');
  if (confidence !== null) parts.push(`confidence ${confidence.toFixed(2)}`);
  const supporting = number('supporting') ?? 0;
  const contradicting = number('contradicting') ?? 0;
  if (supporting || contradicting) parts.push(`${supporting} supporting · ${contradicting} contradicting`);
  const unvalidated = number('unvalidated_citation') ?? 0;
  if (unvalidated) parts.push(`${unvalidated} unvalidated`);
  if (features.scope_matched === false) parts.push('scope mismatch');
  if (features.conflict_unresolved) parts.push('unresolved conflict');
  if (features.ambiguous) parts.push('ambiguous wording');
  if (features.stale) parts.push('stale evidence');
  if (features.human_action_required) parts.push('escalated to a human');
  return parts.length ? parts.join(' · ') : null;
}

/** One case per line, columns shared with every other line: a dataset is a table to audit, not a
 *  stack of cards. The header carries the question each column answers, so the cells stay short. */
const COLUMNS = 'sm:grid-cols-[minmax(8rem,1.5fr)_minmax(5.5rem,1fr)_minmax(5.5rem,1fr)_minmax(4.5rem,0.8fr)_minmax(8rem,auto)]';

const SOURCE_COPY: Record<string, { short: string; title: string }> = {
  DEMO: { short: 'seeded', title: 'Invented for the demonstration dataset, not a reviewer’s answer' },
  HUMAN_RESOLUTION: { short: 'reviewer', title: 'Recorded from a reviewer deciding a live finding' },
  IMPORTED: { short: 'imported', title: 'Labelled by a reviewer from outside a review run' },
};

/** The column header names the value on a wide screen; stacked on a phone the label rides with it. */
function Labeled({
  label,
  value,
  tone = 'text-white/80',
  title,
}: {
  label: string;
  value: string;
  tone?: string;
  title?: string;
}) {
  return (
    <span className={`text-[11px] ${tone}`} title={title}>
      <span className="mr-1 text-white/40 sm:hidden">{label}</span>
      {value}
    </span>
  );
}

function ExampleRow({
  ex,
  busy,
  canLabel,
  onRetire,
}: {
  ex: EvaluationExample;
  busy: boolean;
  canLabel: boolean;
  onRetire: (ex: EvaluationExample, active: boolean) => void;
}) {
  const shape = caseShape(ex.features ?? {});
  const source = SOURCE_COPY[ex.source] || { short: humanLabel(ex.source), title: humanLabel(ex.source) };
  return (
    <div className={`grid grid-cols-1 items-start gap-x-3 gap-y-1 px-3 py-2 ${COLUMNS}`}>
      <div className="min-w-0">
        <p className="flex items-center gap-1.5 text-[11px] font-semibold text-white">
          <span className={ex.active ? '' : 'text-white/40 line-through'}>{humanLabel(ex.category)}</span>
          <span
            className={`inline-flex shrink-0 items-center gap-1 text-[10px] font-normal ${
              ex.source === 'DEMO' ? 'text-amber-300/80' : 'text-white/45'
            }`}
            title={source.title}
          >
            {ex.source === 'DEMO' ? <Beaker className="h-2.5 w-2.5" /> : <UserCheck className="h-2.5 w-2.5" />}
            {source.short}
          </span>
        </p>
        <p className="mt-0.5 truncate text-[11px] text-purple-200/60" title={ex.notes || ex.text || undefined}>
          {shape || source.title}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 sm:contents">
        <Labeled label="reviewer" value={humanLabel(ex.gold_label)} />
        <Labeled label="Argus" value={humanLabel(ex.predicted_label)} />
        <Labeled
          label="agrees"
          value={ex.automating_it_would_be === 'error' ? 'No' : ex.automating_it_would_be === 'correct' ? 'Yes' : '—'}
          tone={
            ex.automating_it_would_be === 'error'
              ? 'text-red-300'
              : ex.automating_it_would_be === 'correct'
              ? 'text-emerald-300'
              : 'text-white/40'
          }
          title={
            ex.automating_it_would_be === 'error'
              ? 'Automating this case would have contradicted the reviewer'
              : ex.automating_it_would_be === 'correct'
              ? 'Automating this case would have agreed with the reviewer'
              : 'No gold label, so this case cannot score the automation'
          }
        />
      </div>
      <div className="flex items-center justify-between gap-2 sm:justify-end">
        <span
          className="text-[11px] tabular-nums text-purple-300/55"
          title={[`score ${ex.score.toFixed(4)}`, ex.score_version, `dataset ${ex.dataset_version}`, absoluteTime(ex.created_at)]
            .filter(Boolean)
            .join(' · ')}
        >
          {ex.score.toFixed(2)} · {relativeTime(ex.created_at)}
        </span>
        {canLabel && (
          <Button
            size="sm"
            variant="ghost"
            className="h-6 shrink-0 px-2 text-[11px] text-white/60 hover:text-white"
            isLoading={busy}
            disabled={busy}
            onClick={() => onRetire(ex, !ex.active)}
            title={
              ex.active
                ? 'Exclude this case from future calibrations. The row and its provenance are kept.'
                : 'Put this case back into the dataset used to fit thresholds.'
            }
          >
            {ex.active ? 'Retire' : 'Restore'}
          </Button>
        )}
      </div>
    </div>
  );
}

export function EvaluationExamplesPanel() {
  const { memberships, currentOrg } = useAuth();
  const role = memberships.find((m) => m.org_id === currentOrg?.id)?.role;
  const canLabel = role === 'ADMIN' || role === 'REVIEWER';
  const { toast } = useToast();

  const [category, setCategory] = useState('');
  const [showDemo, setShowDemo] = useState(true);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const examples = useResource(
    () =>
      listEvaluationExamples({
        category: category || undefined,
        active_only: false,
        limit: 500,
      }),
    { deps: [category], isEmpty: (r) => r.items.length === 0 }
  );
  // The server takes one source per request; hiding the demonstration rows is a display choice
  // about the set already in hand, so it happens here rather than as a second query.
  const rows = (examples.data?.items || []).filter((e) => showDemo || e.source !== 'DEMO');
  // A dataset of a few hundred cases is a thing to sample and audit, not a wall of rows.
  const [visible, setVisible] = useState(8);
  const shown = rows.slice(0, visible);

  const field = (key: keyof typeof EMPTY_FORM) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  const submit = async () => {
    if (busy) return;
    setBusy('add');
    setFormError(null);
    try {
      const created = await addEvaluationExample({
        category: form.category,
        predicted_label: form.predicted_label,
        gold_label: form.gold_label,
        text: form.text.trim(),
        notes: form.notes.trim() || 'Imported by a reviewer from outside a review run.',
        source: 'IMPORTED',
        features: {
          confidence: Number(form.confidence),
          supporting: Number(form.supporting),
          contradicting: Number(form.contradicting),
          unvalidated_citation: Number(form.unvalidated_citation),
          scope_matched: form.scope_matched === 'true',
          stale: form.stale === 'true',
        },
      });
      examples.refetch();
      setOpen(false);
      setForm(EMPTY_FORM);
      toast(
        `Case added — score ${created.score.toFixed(4)}. Counts as real reviewer data.`,
        'success'
      );
    } catch (err) {
      setFormError(
        err instanceof ApiError
          ? err.message
          : `The case did not reach the server. ${err instanceof Error ? err.message : ''}`.trim()
      );
    } finally {
      setBusy(null);
    }
  };

  const retire = async (ex: EvaluationExample, active: boolean) => {
    if (busy) return;
    setBusy(ex.id);
    try {
      const updated = await patchEvaluationExample(ex.id, { active });
      examples.refetch();
      toast(
        active
          ? `Case restored to the ${ex.category.replace(/_/g, ' ').toLowerCase()} dataset (version ${updated.dataset_version}).`
          : `Case retired — no longer affects fitted thresholds (dataset ${updated.dataset_version}).`,
        'success'
      );
    } catch (err) {
      toast(
        err instanceof ApiError ? err.message : 'That change did not reach the server. Nothing was altered.',
        'error'
      );
    } finally {
      setBusy(null);
    }
  };

  const real = rows.filter((e) => e.source !== 'DEMO').length;

  return (
    <div className="rounded-xl border border-white/10 bg-white/[0.02] p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="flex items-center gap-1.5 text-[11px] font-semibold text-purple-300/70">
            <BookMarked className="h-3.5 w-3.5" /> Labelled evaluation cases
          </p>
          <p className="mt-1 max-w-xl text-[11px] leading-snug text-purple-200/70">
            The cases thresholds are fitted from.
          </p>
        </div>
        {canLabel ? (
          <Button size="sm" className="h-7 gap-1.5 text-[11px]" onClick={() => setOpen(true)}>
            <Plus className="h-3.5 w-3.5" /> Add a labelled example
          </Button>
        ) : (
          <span className="text-[11px] text-purple-300/50">Only admins and reviewers can label cases.</span>
        )}
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-2">
        <Select
          aria-label="Filter examples by category"
          className="h-8 w-auto min-w-44 text-[11px]"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          options={[{ value: '', label: 'All categories' }, ...CATEGORIES.map((c) => ({ value: c, label: humanLabel(c) }))]}
        />
        <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-purple-200/75">
          <input
            type="checkbox"
            checked={showDemo}
            onChange={(e) => setShowDemo(e.target.checked)}
            className="rounded border-white/25 bg-white/5 text-amber-400 focus:ring-amber-400"
          />
          Show demonstration rows
        </label>
        {examples.data && (
          <span className="text-[11px] text-purple-300/55 tabular-nums">
            {formatCount(rows.length)} in this selection · {formatCount(real)} real / {formatCount(rows.length - real)} demonstration
          </span>
        )}
      </div>

      <div className="mt-2.5">
        <StateBlock
          resource={examples}
          skeletonRows={2}
          errorTitle="The evaluation dataset could not be read"
          emptyTitle="No labelled cases in this selection"
          emptyBody="Add a labelled case to enable threshold fitting."
          emptyAction={
            canLabel ? (
              <Button size="sm" className="h-7 gap-1.5 text-[11px]" onClick={() => setOpen(true)}>
                <Plus className="h-3.5 w-3.5" /> Add a labelled example
              </Button>
            ) : undefined
          }
        >
          {(r) => (
            <div className="space-y-2">
              {rows.length === 0 ? (
                <p className="rounded-lg border border-dashed border-white/15 px-3 py-2.5 text-[11px] text-purple-300/60">
                  All {formatCount(r.items.length)} cases here are demonstration rows.
                  Turn on “show demonstration rows” to see them.
                </p>
              ) : (
                <>
                  <div className={`hidden sm:grid items-center gap-x-3 border-b border-white/10 px-3 py-1.5 ${COLUMNS}`}>
                    {['Category', 'Reviewer said', 'Argus said', 'Would agree?', 'Score · added'].map((h) => (
                      <span key={h} className="text-[10px] font-semibold uppercase tracking-wide text-white/40">
                        {h}
                      </span>
                    ))}
                  </div>
                  <div className="divide-y divide-white/[0.06]">
                    {shown.map((ex) => (
                      <ExampleRow key={ex.id} ex={ex} busy={busy === ex.id} canLabel={canLabel} onRetire={retire} />
                    ))}
                  </div>
                  {rows.length > shown.length && (
                    <button
                      type="button"
                      onClick={() => setVisible((v) => v + 24)}
                      className="w-full rounded-lg border border-white/10 px-3 py-1.5 text-[11px] font-semibold text-purple-200/80 hover:border-amber-400/40 hover:text-amber-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
                    >
                      Show {formatCount(rows.length - shown.length)} more of {formatCount(rows.length)}
                    </button>
                  )}
                </>
              )}
            </div>
          )}
        </StateBlock>
      </div>

      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Add a labelled evaluation case"
        description="A case with the answer a person already knows; it counts as real data for its category."
        maxWidth="xl"
      >
        <div className="space-y-3 pt-2 text-xs">
          <div className="grid gap-3 sm:grid-cols-3">
            <Select
              label="Category"
              value={form.category}
              onChange={field('category')}
              options={CATEGORIES.map((c) => ({ value: c, label: humanLabel(c) }))}
            />
            <Select
              label="Predicted label"
              value={form.predicted_label}
              onChange={field('predicted_label')}
              options={[
                { value: 'VIOLATION', label: 'Violation' },
                { value: 'CLEARED', label: 'Cleared' },
              ]}
            />
            <Select
              label="Gold label"
              value={form.gold_label}
              onChange={field('gold_label')}
              options={GOLD_LABELS}
            />
          </div>

          <Textarea
            label="The text or claim"
            rows={2}
            maxLength={4000}
            value={form.text}
            onChange={field('text')}
            placeholder="Optional — what the case said"
          />

          <div className="grid gap-3 sm:grid-cols-4">
            <Input
              label="Confidence"
              type="number"
              min={0}
              max={1}
              step={0.05}
              value={form.confidence}
              onChange={field('confidence')}
              hint="0–1 as reported"
            />
            <Input label="Supporting citations" type="number" min={0} max={10000} value={form.supporting} onChange={field('supporting')} />
            <Input label="Contradicting" type="number" min={0} max={10000} value={form.contradicting} onChange={field('contradicting')} />
            <Input
              label="Unvalidated citations"
              type="number"
              min={0}
              max={10000}
              value={form.unvalidated_citation}
              onChange={field('unvalidated_citation')}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Select
              label="Knowledge scope matched"
              value={form.scope_matched}
              onChange={field('scope_matched')}
              options={[
                { value: 'true', label: 'Yes — in scope' },
                { value: 'false', label: 'No — out of scope' },
              ]}
            />
            <Select
              label="Cited knowledge was stale"
              value={form.stale}
              onChange={field('stale')}
              options={[{ value: 'false', label: 'No' }, { value: 'true', label: 'Yes' }]}
            />
          </div>

          <Textarea
            label="Why this is the right label"
            rows={2}
            maxLength={2000}
            value={form.notes}
            onChange={field('notes')}
            placeholder="Kept with the case so a later reviewer can judge the label"
          />

          {formError && (
            <p role="alert" className="text-[11px] text-red-400">
              {formError}
            </p>
          )}

          <p className="text-[11px] leading-snug text-purple-300/55">
            Added as real reviewer data. The score recomputes from these inputs on save.
          </p>

          <div className="flex justify-end gap-2 pt-1">
            <Button variant="outline" onClick={() => setOpen(false)} disabled={busy === 'add'}>
              Cancel
            </Button>
            <Button onClick={submit} isLoading={busy === 'add'} disabled={busy === 'add'}>
              Add case
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
