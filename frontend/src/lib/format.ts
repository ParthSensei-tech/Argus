/**
 * Reading a timestamp or a number the way a reviewer actually reads it.
 *
 * Absolute timestamps are kept one click away in a `title`; the visible value answers "how long ago
 * did this happen", which is the question a queue is sorted by.
 */

const SECOND = 1000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/**
 * The API serialises its timestamps naive — "2026-11-15T15:05:16.014603", no offset — because that
 * is what `datetime.isoformat()` gives back for a UTC value. JavaScript reads a missing offset as
 * *local* time, so a reviewer on UTC+5:30 would see a review submitted one minute ago as "5h ago"
 * and every audit time in the product would be wrong by their clock. Anything without an explicit
 * zone is therefore read as what it is: UTC.
 */
export function parseTimestamp(iso: string | number | null | undefined): Date | null {
  if (iso === null || iso === undefined || iso === '') return null;
  if (typeof iso === 'number') {
    const fromMs = new Date(iso);
    return Number.isNaN(fromMs.getTime()) ? null : fromMs;
  }
  const hasZone = /(?:z|[+-]\d{2}:?\d{2})$/i.test(iso);
  const normalised = hasZone ? iso : `${iso.replace(' ', 'T')}Z`;
  const parsed = new Date(normalised);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

/** The absolute time behind a relative one, in the reader's own zone — for `title` attributes. */
export function absoluteTime(iso: string | number | null | undefined): string {
  const parsed = parseTimestamp(iso);
  return parsed ? parsed.toLocaleString() : '—';
}

export function relativeTime(iso: string | number | null | undefined, now: Date = new Date()): string {
  const then = parseTimestamp(iso);
  if (!then) return '—';
  const delta = now.getTime() - then.getTime();
  if (delta < 0) {
    // A clock a few seconds ahead of ours is a scheduling detail, not information worth a paragraph.
    return 'in a moment';
  }
  if (delta < MINUTE) return 'just now';
  if (delta < HOUR) return `${Math.floor(delta / MINUTE)}m ago`;
  if (delta < DAY) return `${Math.floor(delta / HOUR)}h ago`;
  if (delta < 7 * DAY) return `${Math.floor(delta / DAY)}d ago`;
  return then.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

/** A count of thousands with separators, so "1204" never reads as a year. */
export function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return value.toLocaleString();
}

/** 0.9137 → "91.4%", with the two decimals a calibration table needs and none it does not. */
export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${(value * 100).toFixed(digits)}%`;
}

/** 1 → "1 finding", 3 → "3 findings". Copy that counts something must not read "1 findings". */
export function counted(n: number, singular: string, plural?: string): string {
  return `${formatCount(n)} ${n === 1 ? singular : plural ?? `${singular}s`}`;
}

/**
 * A review status in the sentence the reviewer needs next, not the enum name.
 *
 * The raw value is kept in a `title` on every use, because the API, the docs and the audit trail
 * all speak in enum names and a reader has to be able to match them up.
 */
const REVIEW_STATUS_COPY: Record<string, string> = {
  QUEUED: 'Waiting for a worker',
  EXTRACTING: 'Reading the content',
  LOADING_KNOWLEDGE: 'Loading approved knowledge',
  ANALYZING: 'Seven agents working',
  RESOLVING: 'Adjudicing conflicts',
  CORRECTING: 'Drafting repairs',
  AWAITING_REVIEW: 'Needs your decision',
  COMPLETED: 'Decided',
  FAILED: 'Stopped before finishing',
};

export function reviewStatusLabel(status: string | null | undefined): string {
  if (!status) return '—';
  return REVIEW_STATUS_COPY[status] || status.replace(/_/g, ' ').toLowerCase();
}

/** Read as: how much of this verdict a language model produced. Never a quality judgement. */
const ENGINE_LABELS: Record<string, string> = {
  live: 'Model-produced',
  hybrid: 'Partly model-produced',
  degraded: 'Rules after a model failure',
  'rules-only': 'Rules only',
  // Same words as rules-only: a list of thirty rows cannot carry the reason on every one of them,
  // and engineNote() gives it on hover.
  dev: 'Rules only',
};

export function engineLabel(mode: string | null | undefined): string {
  if (!mode) return 'Engine not recorded';
  return ENGINE_LABELS[mode] || humanLabel(mode);
}

/** Why this run used the engine it did - the sentence the list rows leave to the tooltip. */
export function engineNote(mode: string | null | undefined): string {
  switch (mode) {
    case 'dev':
      return 'No model key is configured for this deployment, so every stage used its deterministic rules.';
    case 'rules-only':
      return 'The configuration asks for deterministic rules only.';
    case 'degraded':
      return 'The model did not answer in time, so the stage rules decided.';
    case 'hybrid':
      return 'Some stages were answered by the model; the rest fell back to their rules.';
    case 'live':
      return 'Every stage was answered by the configured model.';
    default:
      return 'How much of this verdict the model produced.';
  }
}

/** A code with no dedicated copy of its own, in sentence case. Raw enum shouting belongs in the
 *  database, not on a screen. */
export function humanLabel(value: string | null | undefined): string {
  if (!value) return '—';
  return value
    .toLowerCase()
    .replace(/[_-]+/g, ' ')
    .trim()
    .replace(/^(\w)/, (c) => c.toUpperCase());
}

/**
 * Free-text submission metadata (channel, audience, content type) stored as an identifier.
 *
 * `humanLabel` alone turns `enterprise_cto` into "Enterprise cto", so the acronyms people actually
 * write in caps are restored here.
 */
const ACRONYMS: Record<string, string> = {
  cto: 'CTO',
  ceo: 'CEO',
  cfo: 'CFO',
  coo: 'COO',
  vp: 'VP',
  roi: 'ROI',
  soc: 'SOC',
  qa: 'QA',
  it: 'IT',
  api: 'API',
  b2b: 'B2B',
  b2c: 'B2C',
  saas: 'SaaS',
  ocr: 'OCR',
  gmp: 'GMP',
  hcp: 'HCP',
};

export function identifierLabel(value: string | null | undefined): string {
  if (!value) return '—';
  return humanLabel(value)
    .split(' ')
    .map((word) => ACRONYMS[word.toLowerCase()] || word)
    .join(' ');
}

/** Stages that answered from their own rules record an internal engine name rather than a model
 *  anyone picked, so a screen can say "no model used" and keep the identifier one hover away. */
const INTERNAL_ENGINES = /^(dev-mode|deterministic([-_]\w+)?|knowledge-retrieval|rules-only)$/i;

export function isModelName(model: string | null | undefined): boolean {
  return !!model && !INTERNAL_ENGINES.test(model);
}

export function stageEngine(
  model: string | null | undefined,
  tokens: number
): { label: string; title: string; tokens: number } {
  if (model && (tokens > 0 || isModelName(model)))
    return { label: `Model: ${model}`, title: `This stage was answered by ${model}.`, tokens };
  return {
    label: 'No model used',
    title: `Stage engine: ${model || 'not recorded'} - its deterministic rules answered, and no model was called.`,
    tokens,
  };
}

/** A knowledge rule type in the words a reviewer searches for, with the API name kept one hover away. */
const KNOWLEDGE_TYPE_COPY: Record<string, string> = {
  FACT: 'Fact',
  CLAIM: 'Claim',
  GUIDELINE: 'Guideline',
  TERM: 'Approved term',
  PROHIBITED_TERM: 'Banned term',
  POLICY: 'Policy',
  VOICE_RULE: 'Voice rule',
  VISUAL_ASSET: 'Visual asset',
};

export function knowledgeTypeLabel(type: string | null | undefined): string {
  if (!type) return '—';
  return KNOWLEDGE_TYPE_COPY[type] || type.replace(/_/g, ' ').toLowerCase();
}

/** Every rule type a reviewer can pick, in the order the pickers list them. */
export const KNOWLEDGE_TYPES: string[] = Object.keys(KNOWLEDGE_TYPE_COPY);

/**
 * A premise in the proof tree, written as the thing it assumes.
 *
 * The codes read like database columns ("EVIDENCE_AUTHORITATIVE"); a reviewer deciding whether to
 * trust a conclusion needs the claim the premise is making.
 */
const ASSUMPTION_KIND_COPY: Record<string, string> = {
  EVIDENCE_AUTHORITATIVE: 'Source is authoritative',
  RULE_APPLIES: 'Rule applies here',
  EXTRACTION_TRUSTED: 'Extraction is trusted',
  SCOPE_ASSUMPTION: 'Scope matches',
};

export function assumptionKindLabel(kind: string | null | undefined): string {
  if (!kind) return '—';
  return ASSUMPTION_KIND_COPY[kind] || humanLabel(kind);
}
