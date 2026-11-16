'use client';

// Force dynamic rendering — this page reads auth context (localStorage / cookies)
export const dynamic = 'force-dynamic';

import React, { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from '@/lib/auth';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Alert } from '@/components/ui/alert';
import { Shield, ArrowRight } from 'lucide-react';

export default function LoginPage() {
  const router = useRouter();
  const { login, demoLogin } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [selectedDemoRole, setSelectedDemoRole] = useState<'admin' | 'reviewer' | 'editor' | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      await login(email, password);
      router.push('/dashboard');
    } catch (err: any) {
      setError(err.message || 'Login failed. Please check your credentials.');
    } finally {
      setLoading(false);
    }
  };

  const handleInstantDemoLogin = async (role: 'admin' | 'reviewer' | 'editor') => {
    setError(null);
    setLoading(true);
    setSelectedDemoRole(role);
    try {
      await demoLogin(role);
      router.push('/dashboard');
    } catch (err: any) {
      setError(err.message || 'Demo login failed. Retrying with fallback...');
      try {
        const demoEmails = {
          admin: 'admin@argus.demo',
          reviewer: 'reviewer@argus.demo',
          editor: 'editor@argus.demo',
        };
        await login(demoEmails[role], 'Demo1234!');
        router.push('/dashboard');
      } catch (retryErr: any) {
        setError(retryErr.message || 'Could not connect to demo profile.');
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="spotlight-hero flex min-h-screen items-center justify-center p-4 bg-ink-void">
      <div className="fixed inset-0 pointer-events-none overflow-hidden">
        <div className="absolute -top-40 -left-40 w-96 h-96 bg-sakura-600/15 rounded-full blur-3xl" />
        <div className="absolute -bottom-40 left-1/3 w-96 h-96 bg-sakura-900/20 rounded-full blur-3xl" />
      </div>

      <div className="relative w-full max-w-md z-10">
        <div className="mb-6 text-center">
          <div className="inline-flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-tr from-ink-900 via-sakura-950 to-sakura-500 border border-sakura-500/50 shadow-gold-glow">
            <Shield className="h-7 w-7 text-white" />
          </div>
          <h1 className="mt-3 text-2xl font-extrabold tracking-tight gold-gradient-text">
            ARGUS
          </h1>
          <p className="mt-1 text-xs text-white/55">Brand governance for marketing teams</p>
        </div>

        <Card className="glass-strong shadow-2xl shadow-black/60">
          <CardHeader className="pb-3">
            <CardTitle className="text-lg font-bold text-white">Sign in</CardTitle>
          </CardHeader>
          <CardContent>
            {error && (
              <Alert variant="destructive" className="mb-4">
                {error}
              </Alert>
            )}

            <div className="mb-4">
              <p className="hud-label mb-2 text-[11px] font-semibold text-sakura-300">Demo accounts</p>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { role: 'admin', label: 'Admin', name: 'Alex Admin' },
                    { role: 'reviewer', label: 'Reviewer', name: 'Riley Rev' },
                    { role: 'editor', label: 'Editor', name: 'Sam Editor' },
                  ] as const
                ).map((acct) => (
                  <button
                    key={acct.role}
                    type="button"
                    onClick={() => handleInstantDemoLogin(acct.role)}
                    disabled={loading}
                    aria-label={`Sign in as ${acct.label}`}
                    className={`group relative rounded-lg border p-2 text-center transition flex flex-col items-center justify-center ${
                      selectedDemoRole === acct.role
                        ? 'border-sakura-400 bg-sakura-500/20 text-white shadow-neon-sm'
                        : 'border-white/10 bg-white/[0.03] hover:border-sakura-500/50 hover:bg-sakura-500/10 text-white/70'
                    }`}
                  >
                    <span className="text-xs font-bold text-white group-hover:text-sakura-200">{acct.label}</span>
                    <span className="text-[11px] text-sakura-300 font-medium">{acct.name}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="relative my-4 flex items-center justify-center">
              <div className="w-full border-t border-white/10" />
              <span className="absolute bg-ink-900 px-2 text-[11px] text-white/45">or</span>
            </div>

            <form onSubmit={handleSubmit} className="space-y-3.5">
              <div>
                <label className="mb-1 block text-xs font-medium text-white/70">Email</label>
                <Input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="admin@argus.demo"
                  required
                />
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-white/70">Password</label>
                <Input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  required
                />
              </div>

              <Button
                type="submit"
                className="w-full text-ink-void font-bold transition-all"
                isLoading={loading}
              >
                Sign in <ArrowRight className="ml-1 h-4 w-4" />
              </Button>
            </form>
          </CardContent>
          <CardFooter className="justify-center border-t border-white/10 bg-white/[0.02] text-xs text-white/60">
            Need a new workspace?{' '}
            <Link href="/register" className="ml-1 font-semibold text-sakura-400 hover:text-sakura-300 hover:underline">
              Create one
            </Link>
          </CardFooter>
        </Card>
      </div>
    </div>
  );
}
