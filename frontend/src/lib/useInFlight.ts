'use client';

import { useCallback, useRef } from 'react';

/**
 * A guard that flips in the same tick, which React state cannot.
 *
 * `if (busy) return; setBusy(x)` lets a double click through: both handlers read the still-null
 * state before either re-renders, so both POST. For a resolution, an approval or a repair run the
 * second request is not a harmless repeat — it spends the model budget, writes a second audit
 * event, or replaces another reviewer's answer. Keys are held synchronously here; the server-side
 * row lock remains the protection against a second person on a different machine.
 */
export function useInFlight() {
  const held = useRef(new Set<string>());

  const begin = useCallback((key: string) => {
    if (held.current.has(key)) return false;
    held.current.add(key);
    return true;
  }, []);

  const end = useCallback((key: string) => {
    held.current.delete(key);
  }, []);

  return { begin, end };
}
