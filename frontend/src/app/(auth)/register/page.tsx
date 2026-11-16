'use client';

export const dynamic = 'force-dynamic';

import React, { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from '@/lib/auth';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Alert } from '@/components/ui/alert';
import { Shield, Building2, ArrowRight } from 'lucide-react';

export default function RegisterPage() {
  const router = useRouter();
  const { register, createOrg } = useAuth();
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [orgName, setOrgName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  // The account call and the workspace call are two requests. If only the second one lands badly,
  // the sign-in is already valid, so the retry has to be the workspace step and not the whole form.
  const [accountCreated, setAccountCreated] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      if (!accountCreated) {
        await register(email, password, fullName);
        setAccountCreated(true);
      }
      if (orgName.trim()) {
        await createOrg(orgName.trim());
      }
      router.push('/dashboard');
    } catch (err: any) {
      setError(
        accountCreated
          ? 'You are signed in — only the workspace failed. Press the button again.'
          : err.message || 'Could not create the account.'
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="spotlight-hero flex min-h-screen items-center justify-center p-4 bg-ink-void">
      {/* Background rim-light blobs */}
      <div className="fixed inset-0 pointer-events-none overflow-hidden">
        <div className="absolute -top-40 -left-40 w-96 h-96 bg-sakura-600/20 rounded-full blur-3xl" />
        <div className="absolute top-1/3 -right-40 w-96 h-96 bg-sakura-500/15 rounded-full blur-3xl" />
        <div className="absolute -bottom-40 left-1/3 w-96 h-96 bg-sakura-900/25 rounded-full blur-3xl" />
      </div>

      <div className="relative w-full max-w-md z-10">
        <div className="mb-6 text-center">
          <div className="inline-flex h-16 w-16 items-center justify-center rounded-2xl bg-gradient-to-tr from-ink-900 via-sakura-950 to-sakura-500 border border-sakura-500/50 shadow-gold-glow">
            <Shield className="h-8 w-8 text-white" />
          </div>
          <h1 className="mt-4 text-3xl font-extrabold tracking-tight gold-gradient-text">
            ARGUS
          </h1>
          <p className="hud-label mt-2 text-[11px] font-medium text-sakura-300/80">
            Brand governance for marketing teams
          </p>
        </div>

        <Card className="glass-strong shadow-2xl shadow-black/60">
          <CardHeader className="pb-3">
            <CardTitle className="text-xl font-bold text-white">New workspace</CardTitle>
            <CardDescription className="text-xs text-white/60">
              Your account sees only the content and knowledge of the workspace you create here.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {error && (
              <Alert variant="destructive" className="mb-4">
                {error}
              </Alert>
            )}

            <form onSubmit={handleSubmit} className="space-y-3.5">
              <div>
                <label className="mb-1 block text-xs font-medium text-white/70">
                  Full name
                </label>
                <Input
                  disabled={accountCreated}
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Jane Doe"
                  required
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-white/70">
                  Email
                </label>
                <Input
                  disabled={accountCreated}
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="jane@company.com"
                  required
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-white/70">
                  Password
                </label>
                <Input
                  disabled={accountCreated}
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="•••••••• (Min. 8 characters)"
                  required
                  minLength={8}
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-white/70">
                  Workspace name
                </label>
                <div className="relative">
                  <Input
                    type="text"
                    value={orgName}
                    onChange={(e) => setOrgName(e.target.value)}
                    placeholder="Acme Global Inc."
                    className="pl-9"
                    required
                  />
                  <Building2 className="absolute left-3 top-2.5 h-4 w-4 text-sakura-400/70" />
                </div>
              </div>

              <Button
                type="submit"
                className="w-full text-ink-void font-bold transition-all mt-2"
                isLoading={loading}
              >
                Create workspace <ArrowRight className="ml-1 h-4 w-4" />
              </Button>
            </form>
          </CardContent>
          <CardFooter className="justify-center border-t border-white/10 bg-white/[0.02] text-xs text-white/60">
            Already have an account?{' '}
            <Link href="/login" className="ml-1 font-semibold text-sakura-400 hover:text-sakura-300 hover:underline">
              Sign in
            </Link>
          </CardFooter>
        </Card>
      </div>
    </div>
  );
}
