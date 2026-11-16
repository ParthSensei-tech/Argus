'use client';

import React, { useEffect, useRef } from 'react';
import { useRouter } from 'next/navigation';

import { setSessionExpiredHandler } from '@/lib/api';
import { AuthProvider, useAuth } from '@/lib/auth';
import { ToastProvider, useToast } from '@/components/ui/toast';

/**
 * Turns the one signal every screen shares — the stored token stopped working — into one response.
 *
 * Without it, a reviewer whose Render instance spun down and whose token expired mid-shift gets an
 * HTTP 401 on whichever card polls first, and the page keeps polling into a session that cannot
 * answer. Here the session ends once, says why, and goes to the sign-in screen.
 */
function SessionExpiryBridge() {
  const { user, logout } = useAuth();
  const { toast } = useToast();
  const router = useRouter();
  const fired = useRef(false);

  useEffect(() => {
    if (user) fired.current = false;
  }, [user]);

  useEffect(() => {
    setSessionExpiredHandler(() => {
      if (fired.current) return;
      fired.current = true;
      logout();
      toast('Your session expired. Sign in again to continue.', 'error');
      router.replace('/login');
    });
    return () => setSessionExpiredHandler(null);
  }, [logout, toast, router]);

  return null;
}

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <AuthProvider>
      <ToastProvider>
        <SessionExpiryBridge />
        {children}
      </ToastProvider>
    </AuthProvider>
  );
}
