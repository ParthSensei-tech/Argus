'use client';

export const dynamic = 'force-dynamic';

import React, { useState } from 'react';
import Link from 'next/link';
import { useAuth } from '@/lib/auth';
import { ApiError, addMember, listMembers, removeMember, setMemberRole } from '@/lib/api';
import type { Member, Role } from '@/lib/types';
import { useResource } from '@/lib/useResource';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Select } from '@/components/ui/select';
import { StateBlock } from '@/components/ui/state-block';
import { useToast } from '@/components/ui/toast';
import { ROLE_ORDER, roleBadge } from '@/lib/colors';
import { counted, humanLabel } from '@/lib/format';
import { Lock, ShieldCheck, Trash2, UserPlus, Users } from 'lucide-react';

/** What each role can actually do — read off the API's own role gates, not aspirational copy. */
const ROLE_CAPABILITIES: Record<Role, string> = {
  ADMIN:
    'Everything below, plus members, roles, calibration, seed data, audit verification.',
  REVIEWER:
    'Decide reviews and knowledge, fit calibrations, accept corrections, reassess impact.',
  EDITOR:
    'Submit and re-run content, upload knowledge, accept corrections on their own copy.',
  VIEWER:
    'Read everything. The API refuses their writes.',
};

const ROLE_OPTIONS = ROLE_ORDER.map((r) => ({ value: r, label: humanLabel(r) }));

function initials(name: string, email: string): string {
  const source = name.trim() || email;
  const parts = source.split(/[\s@._-]+/).filter(Boolean);
  return (parts[0]?.[0] || '?').concat(parts[1]?.[0] || '').toUpperCase();
}

export default function TeamPage() {
  const { user, memberships, currentOrg } = useAuth();
  const role = memberships.find((m) => m.org_id === currentOrg?.id)?.role;
  const isAdmin = role === 'ADMIN';
  const { toast } = useToast();

  const [busy, setBusy] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const [email, setEmail] = useState('');
  const [newRole, setNewRole] = useState<Role>('REVIEWER');
  const [formError, setFormError] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<Member | null>(null);

  const team = useResource(() => listMembers(), {
    deps: [currentOrg?.id, isAdmin],
    isEmpty: (rows) => rows.length === 0,
  });

  const message = (err: unknown, fallback: string) =>
    err instanceof ApiError ? err.message : `${fallback} ${err instanceof Error ? err.message : ''}`.trim();

  const invite = async () => {
    if (busy) return;
    setBusy('add');
    setFormError(null);
    try {
      const created = await addMember(email.trim(), newRole);
      team.refetch();
      setAddOpen(false);
      setEmail('');
      setNewRole('REVIEWER');
      toast(`${created.email || 'That member'} is now ${humanLabel(created.role)} in ${currentOrg?.name || 'this workspace'}.`, 'success');
    } catch (err) {
      // 404 here means "no such account yet", which is the useful sentence, so show the server's.
      setFormError(message(err, 'The invitation failed. Nothing was changed.'));
    } finally {
      setBusy(null);
    }
  };

  const changeRole = async (member: Member, next: Role) => {
    if (busy || next === member.role) return;
    setBusy(member.id);
    try {
      await setMemberRole(member.id, next);
      team.refetch();
      toast(`${member.email || 'That member'} is now ${next}. ${next === 'VIEWER' ? 'Their write access ends immediately.' : ''}`.trim(), 'success');
    } catch (err) {
      toast(message(err, 'The role change was not saved.'), 'error');
    } finally {
      setBusy(null);
    }
  };

  const remove = async (member: Member) => {
    if (busy) return;
    setBusy(member.id);
    setConfirmRemove(null);
    try {
      await removeMember(member.id);
      team.refetch();
      toast(
        `${member.email || 'That member'} no longer has access. Their decisions and audit entries stay.`,
        'success'
      );
    } catch (err) {
      toast(message(err, 'The member was not removed.'), 'error');
    } finally {
      setBusy(null);
    }
  };

  const rows = team.data || [];
  const isSelf = (m: Member) => !!user && m.user_id === user.id;

  return (
    <div className="space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between border-b border-white/10 pb-4">
        <div>
          <h1 className="text-xl font-bold tracking-tight text-white">Team &amp; roles</h1>
          <p
            className="mt-1 text-xs text-white/50"
            title="Roles are enforced by the API on every request; this screen grants them, it is not the gate."
          >
            Who can decide what in {currentOrg?.name || 'this workspace'}.
          </p>
        </div>
        {isAdmin && (
          <Button size="sm" className="gap-1.5 text-xs" onClick={() => setAddOpen(true)}>
            <UserPlus className="h-4 w-4" /> Add member
          </Button>
        )}
      </div>

      {!isAdmin && (
        <Card>
          <CardContent className="flex items-start gap-3 px-4 py-4 text-xs text-white/70">
            <Lock className="mt-0.5 h-4 w-4 shrink-0 text-warn-400" />
            <p>
              Members and roles are admin-only, so this view is read-only for a{' '}
              <strong className="text-white">{humanLabel(role)}</strong>. Your decisions live in{' '}
              <Link href="/reviews" className="font-semibold text-white underline underline-offset-2">
                Reviews
              </Link>{' '}
              and{' '}
              <Link href="/knowledge" className="font-semibold text-white underline underline-offset-2">
                Knowledge
              </Link>
              .
            </p>
          </CardContent>
        </Card>
      )}

      {isAdmin && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-3 space-y-0 border-b border-white/10 px-4 py-3">
            <CardTitle className="flex items-center gap-2 text-sm font-semibold text-white">
              <Users className="h-4 w-4 text-white/50" />
              Members
            </CardTitle>
            <span className="text-[11px] tabular-nums text-white/50">
              {team.isLoading
                ? 'checking…'
                : ROLE_ORDER.map((r) => counted(rows.filter((m) => m.role === r).length, r.toLowerCase())).join(' · ')}
            </span>
          </CardHeader>
          <CardContent className="px-4 py-3">
            <StateBlock
              resource={team}
              skeletonRows={3}
              errorTitle="The member list could not be read"
              emptyTitle="No other members yet"
              emptyBody="Add a reviewer so a conclusion is never self-approved."
              emptyAction={
                <Button size="sm" className="gap-1.5 text-xs" onClick={() => setAddOpen(true)}>
                  <UserPlus className="h-3.5 w-3.5" /> Add member
                </Button>
              }
            >
              {(members) => (
                <div className="divide-y divide-white/[0.07]">
                  {members.map((m) => {
                    const self = isSelf(m);
                    return (
                      <div key={m.id} className="flex flex-wrap items-center gap-3 py-2.5">
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-white/15 bg-white/[0.06] text-[11px] font-semibold text-white/70">
                          {initials(m.full_name, m.email)}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="truncate text-xs font-semibold text-white">
                              {m.full_name || m.email || 'Unnamed account'}
                            </span>
                            {self && <Badge variant="outline" className="text-[11px]">you</Badge>}
                          </div>
                          <p className="truncate text-[11px] text-white/45">{m.email}</p>
                        </div>

                        {self ? (
                          <span
                            className="shrink-0 text-[11px] text-white/45"
                            title="The API refuses an admin demoting or removing their own membership, so the last admin cannot lock the workspace."
                          >
                            <ShieldCheck className="mr-1 inline h-3.5 w-3.5 text-emerald-400" />
                            <span className="capitalize">{m.role.toLowerCase()}</span> — cannot remove yourself
                          </span>
                        ) : (
                          <div className="flex shrink-0 items-center gap-2">
                            <Select
                              aria-label={`Role for ${m.email || m.full_name || 'this member'}`}
                              className="h-8 w-28 text-[11px]"
                              value={m.role}
                              disabled={busy === m.id}
                              onChange={(e) => changeRole(m, e.target.value as Role)}
                              options={ROLE_OPTIONS}
                            />
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-8 gap-1 text-[11px] text-red-300"
                              isLoading={busy === m.id}
                              disabled={!!busy && busy !== m.id}
                              onClick={() => setConfirmRemove(m)}
                            >
                              <Trash2 className="h-3.5 w-3.5" /> Remove
                            </Button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </StateBlock>
          </CardContent>
        </Card>
      )}

      {isAdmin && (
        <Card>
          <CardHeader className="border-b border-white/10 px-4 py-3">
            <CardTitle
              className="text-sm font-semibold text-white"
              title="What the deployed endpoints require today."
            >
              Role permissions
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-1.5 px-4 py-3">
            {ROLE_ORDER.map((r) => (
              <div key={r} className="flex flex-wrap items-center gap-3 py-1">
                <Badge variant={roleBadge(r)} className="w-24 shrink-0 justify-center text-[11px]">
                  {humanLabel(r)}
                </Badge>
                <p className="min-w-0 flex-1 text-[11px] text-white/65">{ROLE_CAPABILITIES[r]}</p>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      <Dialog
        open={addOpen}
        onClose={() => setAddOpen(false)}
        title="Add a member"
        description="They need an Argus account first — Argus sends no invitation."
      >
        <div className="space-y-3 pt-2 text-xs">
          <Input
            label="Email on their Argus account"
            type="email"
            maxLength={255}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="reviewer@company.com"
          />
          <Select
            label="Role"
            value={newRole}
            onChange={(e) => setNewRole(e.target.value as Role)}
            options={ROLE_OPTIONS}
            hint={ROLE_CAPABILITIES[newRole]}
          />
          {formError && (
            <p role="alert" className="text-[11px] text-red-400">
              {formError}
            </p>
          )}
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="outline" onClick={() => setAddOpen(false)} disabled={busy === 'add'}>
              Cancel
            </Button>
            <Button onClick={invite} isLoading={busy === 'add'} disabled={busy === 'add' || !email.trim()}>
              Add member
            </Button>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={!!confirmRemove}
        onClose={() => setConfirmRemove(null)}
        title="Remove this member?"
        maxWidth="sm"
      >
        {confirmRemove && (
          <div className="space-y-3 pt-2 text-xs">
            <p className="text-white/70">
              {confirmRemove.email} loses access to {currentOrg?.name || 'this workspace'} now; their
              decisions and audit entries stay.
            </p>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setConfirmRemove(null)} disabled={!!busy}>
                Cancel
              </Button>
              <Button variant="destructive" onClick={() => remove(confirmRemove)} isLoading={busy === confirmRemove.id}>
                Remove access
              </Button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
