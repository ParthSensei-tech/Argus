'use client';

import React from 'react';
import { AppLayout } from '@/components/layout/app-layout';

// The signed-in screens sit inside `Providers` at the root layout, which owns AuthProvider.
// Mounting a second AuthProvider here shadowed it, so the two trees had separate sessions.
export default function AppRootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <AppLayout>{children}</AppLayout>;
}
