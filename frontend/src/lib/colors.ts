import type { BadgeVariant } from '@/components/ui/badge';

export const ENTITY_COLORS: Record<string, { bg: string; border: string; text: string; glow: string }> = {
  ORGANISATION: { bg: '#14020C', border: '#FA0980', text: '#FEFEFE', glow: 'rgba(250, 9, 128, 0.45)' },
  REVIEW: { bg: '#1A0410', border: '#FF4DA3', text: '#FEFEFE', glow: 'rgba(255, 77, 163, 0.4)' },
  CONTENT_ITEM: { bg: '#0F0F14', border: '#FEFEFE', text: '#FEFEFE', glow: 'rgba(254, 254, 254, 0.25)' },
  CONTENT_VERSION: { bg: '#0A0A0F', border: '#A8A8B8', text: '#FEFEFE', glow: 'rgba(168, 168, 184, 0.3)' },
  SOURCE_DOCUMENT: { bg: '#031816', border: '#2DD4BF', text: '#FEFEFE', glow: 'rgba(45, 212, 191, 0.4)' },
  GUIDELINE: { bg: '#0C0D12', border: '#8E93A8', text: '#FEFEFE', glow: 'rgba(142, 147, 168, 0.3)' },
  POLICY_RULE: { bg: '#1C0B04', border: '#FF6B35', text: '#FEFEFE', glow: 'rgba(255, 107, 53, 0.4)' },
  FACT: { bg: '#04121F', border: '#4DA6FF', text: '#FEFEFE', glow: 'rgba(77, 166, 255, 0.4)' },
  CLAIM: { bg: '#03161B', border: '#38E1FF', text: '#FEFEFE', glow: 'rgba(56, 225, 255, 0.4)' },
  TERM: { bg: '#1A1503', border: '#FFD84D', text: '#FEFEFE', glow: 'rgba(255, 216, 77, 0.35)' },
  PROHIBITED_TERM: { bg: '#1F040C', border: '#FF4D6D', text: '#FEFEFE', glow: 'rgba(255, 77, 109, 0.5)' },
  FINDING: { bg: '#1C0206', border: '#FF1744', text: '#FEFEFE', glow: 'rgba(255, 23, 68, 0.5)' },
  APPROVAL_DECISION: { bg: '#03170F', border: '#34D399', text: '#FEFEFE', glow: 'rgba(52, 211, 153, 0.4)' },
};

export const NODE_FALLBACK = {
  bg: '#0A0A0F',
  border: '#FA0980',
  text: '#FEFEFE',
  glow: 'rgba(250, 9, 128, 0.3)',
};

export const EDGE_COLORS = {
  default: '#FA0980',
  contradicts: '#FF1744',
  label: '#FFC2DF',
  labelBg: '#050508',
};

export function riskBadge(risk: string | null | undefined): BadgeVariant {
  switch (risk) {
    case 'CRITICAL':
      return 'destructive';
    case 'HIGH':
      return 'warning';
    case 'MEDIUM':
      return 'secondary';
    default:
      return 'success';
  }
}

export function severityBadge(severity: string | null | undefined): BadgeVariant {
  switch (severity) {
    case 'CRITICAL':
      return 'destructive';
    case 'MAJOR':
      return 'warning';
    case 'MINOR':
      return 'secondary';
    default:
      return 'outline';
  }
}

export function knowledgeStatusBadge(status: string | null | undefined): BadgeVariant {
  switch (status) {
    case 'APPROVED':
      return 'success';
    case 'REJECTED':
      return 'destructive';
    default:
      return 'warning';
  }
}

export function agentStatusBadge(status: string | null | undefined): BadgeVariant {
  switch (status) {
    case 'SUCCESS':
      return 'success';
    case 'FAILED':
      return 'destructive';
    case 'NOT_APPLICABLE':
    case 'NEVER_RAN':
      return 'secondary';
    default:
      return 'warning';
  }
}

export function impactSeverityBadge(severity: string | null | undefined): BadgeVariant {
  switch (severity) {
    case 'HIGH':
    case 'CRITICAL':
      return 'destructive';
    case 'MEDIUM':
      return 'warning';
    default:
      return 'secondary';
  }
}

export function decisionBadge(decision: string | null | undefined): BadgeVariant {
  return decision === 'APPROVE' ? 'success' : 'destructive';
}

export function reviewStatusAccent(status: string | null | undefined): { text: string; border: string } {
  switch (status) {
    case 'COMPLETED':
      return { text: 'text-emerald-400', border: 'border-emerald-500/40' };
    case 'FAILED':
      return { text: 'text-red-400', border: 'border-red-500/40' };
    case 'AWAITING_REVIEW':
      return { text: 'text-warn-400', border: 'border-warn-500/40' };
    default:
      return { text: 'text-sakura-400', border: 'border-sakura-500/40' };
  }
}

/** Selective-prediction outcome. ABSTAINED is deliberately not styled as a failure: it is the
 *  system declining to claim a result, which is the correct behaviour under uncertainty. */
export function outcomeBadge(outcome: string | null | undefined): BadgeVariant {
  switch (outcome) {
    case 'ACCEPTED':
      return 'success';
    case 'REJECTED':
      return 'destructive';
    default:
      return 'warning';
  }
}

export function automatedDecisionBadge(decision: string | null | undefined): BadgeVariant {
  switch (decision) {
    case 'ACCEPT':
      return 'success';
    case 'REJECT':
      return 'destructive';
    case 'ABSTAIN':
      return 'warning';
    default:
      return 'secondary';
  }
}

export function calibrationStatusBadge(status: string | null | undefined): BadgeVariant {
  return status === 'VALID' ? 'success' : 'secondary';
}

export function humanAgreementBadge(agreement: string | null | undefined): BadgeVariant {
  switch (agreement) {
    case 'CORRECT':
      return 'success';
    case 'INCORRECT':
      return 'destructive';
    default:
      return 'secondary';
  }
}

/** The four workspace roles, in the order a team screen lists them. */
export const ROLE_ORDER = ['ADMIN', 'REVIEWER', 'EDITOR', 'VIEWER'] as const;

export function roleBadge(role: string | null | undefined): BadgeVariant {
  switch (role) {
    case 'ADMIN':
      return 'default';
    case 'REVIEWER':
      return 'success';
    case 'EDITOR':
      return 'warning';
    default:
      return 'secondary';
  }
}
