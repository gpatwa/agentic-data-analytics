import { CheckCircle2, CircleDashed, FlaskConical, Lock, type LucideIcon } from 'lucide-react';
import { cn } from '@/lib/utils';

export type Stage = 'pilot' | 'validation' | 'unavailable' | 'planned';

const STAGES: Record<Stage, { label: string; icon: LucideIcon; ring: string; iconColor: string }> = {
  pilot: { label: 'Live in pilot', icon: CheckCircle2, ring: 'ring-knowledge/40 bg-knowledge/10', iconColor: 'text-knowledge' },
  validation: { label: 'In internal validation', icon: FlaskConical, ring: 'ring-data/40 bg-data/10', iconColor: 'text-data' },
  unavailable: { label: 'Not available to customers', icon: Lock, ring: 'ring-governance/40 bg-governance/10', iconColor: 'text-governance' },
  planned: { label: 'Planned', icon: CircleDashed, ring: 'ring-border-strong border border-dashed border-border-strong bg-surface-muted', iconColor: 'text-fg-muted' },
};

// The label is neutral text on a tinted ring, with an icon: the stage is never carried by colour alone.
export function StatusBadge({ state }: { state: Stage }) {
  const st = STAGES[state];
  return (
    <span className={cn('inline-flex items-center gap-1.5 text-xs font-medium text-fg rounded-full px-2.5 py-0.5 ring-1', st.ring)}>
      <st.icon className={cn('w-3 h-3', st.iconColor)} aria-hidden="true" />
      {st.label}
    </span>
  );
}

export function Badges({ states }: { states: Stage[] }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {states.map((s) => (
        <StatusBadge key={s} state={s} />
      ))}
    </div>
  );
}
