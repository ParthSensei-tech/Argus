import React, { createContext, useContext, useState } from 'react';

interface TabsContextValue {
  activeTab: string;
  setActiveTab: (val: string) => void;
}

const TabsContext = createContext<TabsContextValue | null>(null);

export function Tabs({
  defaultValue,
  value,
  onValueChange,
  children,
  className = '',
}: {
  defaultValue?: string;
  value?: string;
  onValueChange?: (val: string) => void;
  children: React.ReactNode;
  className?: string;
}) {
  const [internalTab, setInternalTab] = useState(defaultValue || '');
  const activeTab = value !== undefined ? value : internalTab;

  const setActiveTab = (val: string) => {
    if (value === undefined) setInternalTab(val);
    onValueChange?.(val);
  };

  return (
    <TabsContext.Provider value={{ activeTab, setActiveTab }}>
      <div className={className}>{children}</div>
    </TabsContext.Provider>
  );
}

export function TabsList({
  children,
  className = '',
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={[
        'inline-flex h-10 items-center justify-center rounded-xl bg-white/[0.04] border border-white/10 backdrop-blur-md p-1 text-white/60',
        className,
      ].join(' ')}
    >
      {children}
    </div>
  );
}

export function TabsTrigger({
  value,
  children,
  className = '',
  /** Unavailable in this deployment. Kept visible and labelled with `reason` — a tab that simply
   *  vanished reads as a bug, whereas a disabled one with a sentence next to it reads as a product. */
  disabled = false,
  reason = '',
  title,
}: {
  value: string;
  children: React.ReactNode;
  className?: string;
  disabled?: boolean;
  reason?: string;
  title?: string;
}) {
  const ctx = useContext(TabsContext);
  if (!ctx) throw new Error('TabsTrigger must be used inside Tabs');

  const isActive = ctx.activeTab === value;

  return (
    <button
      type="button"
      onClick={() => !disabled && ctx.setActiveTab(value)}
      disabled={disabled}
      aria-disabled={disabled}
      title={title || (disabled ? reason : undefined)}
      className={[
        'inline-flex items-center justify-center whitespace-nowrap rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sakura-400',
        disabled
          ? 'cursor-not-allowed text-white/30 hover:bg-transparent'
          : isActive
          ? 'bg-gradient-to-r from-sakura-500 via-sakura-400 to-[#FF6FB5] text-ink-void shadow-neon-sm font-bold'
          : 'text-white/60 hover:text-white hover:bg-white/[0.06]',
        className,
      ].join(' ')}
    >
      {children}
    </button>
  );
}

export function TabsContent({
  value,
  children,
  className = '',
}: {
  value: string;
  children: React.ReactNode;
  className?: string;
}) {
  const ctx = useContext(TabsContext);
  if (!ctx) throw new Error('TabsContent must be used inside Tabs');

  if (ctx.activeTab !== value) return null;

  return <div className={['mt-4 focus-visible:outline-none', className].join(' ')}>{children}</div>;
}
