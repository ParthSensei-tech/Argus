import React from 'react';

export type BadgeVariant =
  | 'default'
  | 'destructive'
  | 'warning'
  | 'success'
  | 'secondary'
  | 'outline';

interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
}

const variantClasses: Record<BadgeVariant, string> = {
  default:
    'bg-sakura-500/15 text-sakura-300 border-sakura-500/40 shadow-[0_0_10px_rgba(250,9,128,0.15)]',
  destructive:
    'bg-red-500/20 text-red-300 border-red-500/40',
  warning:
    'bg-warn-500/15 text-warn-300 border-warn-500/40',
  success:
    'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  secondary:
    'bg-white/[0.06] text-white/70 border-white/15',
  outline:
    'bg-transparent text-white/70 border-white/20',
};

export function Badge({
  variant = 'default',
  className = '',
  children,
  ...props
}: BadgeProps) {
  return (
    <span
      className={[
        'inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold transition-colors',
        variantClasses[variant],
        className,
      ].join(' ')}
      {...props}
    >
      {children}
    </span>
  );
}
