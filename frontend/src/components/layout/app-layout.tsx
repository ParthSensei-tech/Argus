'use client';

import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useAuth } from '@/lib/auth';
import { Sidebar } from './sidebar';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Alert } from '@/components/ui/alert';
import { LoadingSpinner } from '@/components/ui/spinner';
import { ErrorBlock } from '@/components/ui/state-block';
import { Building2, Menu, X } from 'lucide-react';

/** The one screen a signed-in user with no organisation can be on. Without it every page in the
 *  app renders as a wall of errors, and creating a workspace is only reachable from registration. */
function NoWorkspace() {
  const { createOrg } = useAuth();
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    setError(null);
    try {
      await createOrg(name.trim());
    } catch (err: any) {
      setError(err?.message || 'The workspace was not created.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-ink-void p-6">
      <div className="w-full max-w-sm">
        <div className="mb-5 flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-sakura-500/40 bg-sakura-500/10">
            <Building2 className="h-5 w-5 text-sakura-400" />
          </div>
          <div>
            <h1 className="text-lg font-bold text-white">Create a workspace</h1>
            <p className="text-xs text-white/50">Your account has no workspace yet.</p>
          </div>
        </div>
        {error && (
          <Alert variant="destructive" className="mb-3">
            {error}
          </Alert>
        )}
        <form onSubmit={submit} className="space-y-3">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Workspace name"
            aria-label="Workspace name"
            autoFocus
            required
          />
          <Button type="submit" className="w-full" isLoading={saving}>
            Create workspace
          </Button>
        </form>
      </div>
    </div>
  );
}

export function AppLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { user, loading, bootError, retryBoot, currentOrg, memberships } = useAuth();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  React.useEffect(() => {
    if (!loading && !user && !bootError) {
      router.push('/login');
    }
  }, [loading, user, bootError, router]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-ink-void">
        <div className="text-center">
          <LoadingSpinner size="lg" className="mb-4" />
          <p className="hud-label text-xs text-sakura-300/80">Loading…</p>
        </div>
      </div>
    );
  }

  // A signed-in reviewer whose API went to sleep: keep the session, say what happened, offer the
  // retry. Sending them to the sign-in screen would be a lie about why the page is empty.
  if (!user && bootError) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-ink-void p-6">
        <div className="w-full max-w-lg">
          <ErrorBlock
            error={bootError}
            title="Argus could not reach its API"
            onRetry={retryBoot}
          />
          <p className="mt-3 text-[11px] leading-relaxed text-white/50">
            Your sign-in is still saved, so nothing here was lost — this screen is waiting on the
            server, not on you. A free host that has spun down can take a minute to wake; use
            Try again to re-check it.
          </p>
        </div>
      </div>
    );
  }

  if (!user) {
    return null;
  }

  if (!currentOrg && memberships.length === 0) {
    return <NoWorkspace />;
  }

  return (
    <div className="min-h-screen bg-ink-void text-white">
      {/* Mobile top bar */}
      <div className="fixed inset-x-0 top-0 z-50 flex h-14 items-center justify-between border-b border-white/10 bg-ink-950/80 px-4 backdrop-blur-xl lg:hidden">
        <span className="text-base font-extrabold tracking-tight gold-gradient-text">ARGUS</span>
        <button
          onClick={() => setMobileNavOpen((v) => !v)}
          className="rounded-lg border border-white/10 bg-white/[0.05] p-2 text-sakura-300 hover:border-sakura-500/50 hover:text-sakura-200 transition"
          aria-label={mobileNavOpen ? 'Close navigation' : 'Open navigation'}
        >
          {mobileNavOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </div>

      {/* Backdrop for mobile drawer */}
      {mobileNavOpen && (
        <div
          className="fixed inset-0 z-30 bg-ink-void/70 backdrop-blur-sm lg:hidden"
          onClick={() => setMobileNavOpen(false)}
        />
      )}

      <Sidebar open={mobileNavOpen} onClose={() => setMobileNavOpen(false)} />

      <div className="pt-14 lg:pt-0 lg:pl-64">
        <main className="min-h-screen p-4 sm:p-8 max-w-7xl mx-auto">{children}</main>
      </div>
    </div>
  );
}
