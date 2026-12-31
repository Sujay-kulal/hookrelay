import { CheckCircle2, Clock, Loader2, RefreshCw, XOctagon, type LucideIcon } from 'lucide-react';
import type { EventStatus } from '@/api/types';

interface StatusConfig {
  label: string;
  Icon: LucideIcon;
  classes: string;
  spin?: boolean;
}

const STATUS_CONFIG: Record<EventStatus, StatusConfig> = {
  pending: {
    label: 'Pending',
    Icon: Clock,
    classes: 'border-zinc-500/25 bg-zinc-500/10 text-zinc-600 dark:text-zinc-400',
  },
  delivering: {
    label: 'Delivering',
    Icon: Loader2,
    classes: 'border-blue-500/25 bg-blue-500/10 text-blue-600 dark:text-blue-400',
    spin: true,
  },
  delivered: {
    label: 'Delivered',
    Icon: CheckCircle2,
    classes: 'border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
  },
  retrying: {
    label: 'Retrying',
    Icon: RefreshCw,
    classes: 'border-amber-500/25 bg-amber-500/10 text-amber-700 dark:text-amber-400',
  },
  dead_letter: {
    label: 'Dead Letter',
    Icon: XOctagon,
    classes: 'border-red-500/25 bg-red-500/10 text-red-700 dark:text-red-400',
  },
};

export function StatusBadge({ status }: { status: EventStatus }) {
  const { label, Icon, classes, spin } = STATUS_CONFIG[status] ?? STATUS_CONFIG.pending;

  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-medium ${classes}`}
    >
      <Icon className={`h-3 w-3 shrink-0 ${spin ? 'animate-spin' : ''}`} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}
