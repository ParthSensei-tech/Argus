'use client';

import React from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useAuth } from '@/lib/auth';
import { humanLabel } from '@/lib/format';
import {
  Shield,
  LayoutDashboard,
  FileCheck2,
  FilePlus,
  BookOpen,
  Network,
  AlertTriangle,
  History,
  LogOut,
  Building2,
  Crown,
  Users,
} from 'lucide-react';

const navItems: { href: string; label: string; icon: typeof Shield; adminOnly?: boolean }[] = [
  { href: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { href: '/reviews', label: 'Reviews', icon: FileCheck2 },
  { href: '/reviews/new', label: 'Submit content', icon: FilePlus },
  { href: '/knowledge', label: 'Knowledge', icon: BookOpen },
  { href: '/graph', label: 'Graph', icon: Network },
  { href: '/impact', label: 'Change impact', icon: AlertTriangle },
  { href: '/audit', label: 'Audit trail', icon: History },
  // Membership is admin-only at the API, so the entry point appears for the role that can use it.
  { href: '/team', label: 'Team & roles', icon: Users, adminOnly: true },
];

export function Sidebar({ open = true, onClose }: { open?: boolean; onClose?: () => void }) {
  const pathname = usePathname();
  const { user, memberships, currentOrg, setCurrentOrg, logout } = useAuth();
  const myRole = memberships.find((m) => m.org_id === currentOrg?.id)?.role;
  const visibleNav = navItems.filter((item) => !item.adminOnly || myRole === 'ADMIN');

  return (
    <aside
      className={[
        'fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-white/10 bg-ink-950/85 backdrop-blur-2xl transition-transform duration-200',
        'shadow-[0_0_60px_-15px_rgba(250,9,128,0.15)]',
        open ? 'translate-x-0' : '-translate-x-full',
        'lg:translate-x-0',
      ].join(' ')}
    >
      {/* Brand Header */}
      <div className="flex h-16 shrink-0 items-center gap-3 border-b border-white/10 bg-white/[0.02] px-6">
        <div className="relative flex h-10 w-10 items-center justify-center rounded-xl border border-sakura-500/50 bg-gradient-to-tr from-ink-900 via-ink-800 to-sakura-950 shadow-neon-sm">
          <Shield className="h-5 w-5 text-sakura-400" />
        </div>
        <div>
          <span className="text-xl font-extrabold tracking-tight gold-gradient-text">
            ARGUS
          </span>
          <span className="hud-label block font-bold text-sakura-300/80 uppercase">
            Brand Governance
          </span>
        </div>
      </div>

      {/* Org Selector */}
      <div className="border-b border-white/10 p-3.5">
        <div className="relative flex items-center justify-between rounded-lg border border-sakura-500/25 bg-white/[0.04] p-2.5 shadow-sm backdrop-blur-md">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <Building2 className="h-4 w-4 shrink-0 text-sakura-400/80" />
            <div className="truncate">
              <p className="truncate text-xs font-semibold text-white">
                {currentOrg?.name || 'No workspace'}
              </p>
              <div className="flex items-center gap-1.5 mt-0.5">
                {memberships.find((m) => m.org_id === currentOrg?.id)?.role && (
                  <span className="inline-flex items-center gap-1 rounded border border-sakura-500/40 bg-sakura-500/20 px-1.5 py-0.5 text-[11px] font-semibold text-sakura-200">
                    {myRole === 'ADMIN' && <Crown className="h-2.5 w-2.5" />}
                    {humanLabel(myRole)}
                  </span>
                )}
              </div>
            </div>
          </div>
          {memberships.length > 1 && (
            <select
              value={currentOrg?.id || ''}
              onChange={(e) => {
                const target = memberships.find((m) => m.org_id === e.target.value);
                if (target) {
                  setCurrentOrg({
                    id: target.org_id,
                    name: target.org_name,
                    slug: target.org_name.toLowerCase().replace(/[^a-z0-9]+/g, '-'),
                  });
                }
              }}
              className="absolute inset-0 cursor-pointer opacity-0"
              title="Switch workspace"
            >
              {memberships.map((m) => (
                <option key={m.org_id} value={m.org_id} className="bg-ink-900 text-white">
                  {m.org_name} ({humanLabel(m.role)})
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-1.5 overflow-y-auto p-3 scrollbar-thin">
        {visibleNav.map((item) => {
          const Icon = item.icon;
          const isActive =
            pathname === item.href ||
            (item.href !== '/dashboard' && pathname?.startsWith(item.href));

          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onClose}
              className={[
                'group relative flex items-center gap-3 rounded-lg px-3 py-2.5 text-xs font-medium transition-all duration-150 overflow-hidden',
                isActive
                  ? 'bg-sakura-500/12 font-semibold text-sakura-200 border border-sakura-500/35 shadow-neon-sm'
                  : 'text-white/60 hover:bg-white/[0.05] hover:text-white',
              ].join(' ')}
            >
              {isActive && (
                <span className="absolute left-0 top-0 h-full w-[2px] bg-gradient-to-b from-sakura-400 to-sakura-600 shadow-[0_0_8px_rgba(250,9,128,0.8)]" />
              )}
              <Icon
                className={[
                  'h-4 w-4 shrink-0 transition-colors',
                  isActive
                    ? 'text-sakura-400'
                    : 'text-white/40 group-hover:text-sakura-300/80',
                ].join(' ')}
              />
              {item.label}
            </Link>
          );
        })}
      </nav>

      {/* User Footer */}
      <div className="border-t border-white/10 p-3 bg-white/[0.02]">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-sakura-500/20 border border-sakura-500/40 text-xs font-bold text-sakura-200">
              {user?.full_name
                ? user.full_name
                    .split(' ')
                    .map((n) => n[0])
                    .join('')
                    .toUpperCase()
                : 'U'}
            </div>
            <div className="truncate">
              <p className="truncate text-xs font-semibold text-white">
                {user?.full_name || 'Signed in'}
              </p>
              <p className="truncate text-[11px] font-mono text-white/50">{user?.email || '—'}</p>
            </div>
          </div>
          <button
            onClick={logout}
            title="Log out"
            aria-label="Log out"
            className="rounded-lg p-1.5 text-white/50 hover:bg-sakura-500/15 hover:text-sakura-300 transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>
    </aside>
  );
}
