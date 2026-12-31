import { StatusBadge } from '@/components/ui/badge';
import { Checkbox } from '@/components/ui/checkbox';
import type { RunListItem } from '@/lib/api/endpoints/runs';
import { formatDuration } from '@/lib/run-utils';

export function ResultRow({
  run,
  factorValues,
  checked,
  atCap,
  disabled,
  onToggle,
  onSwapIn,
}: {
  run: RunListItem;
  factorValues?: string;
  checked: boolean;
  atCap: boolean;
  disabled: boolean;
  onToggle: (checked: boolean) => void;
  onSwapIn: () => void;
}) {
  const duration = formatDuration(run.duration_hours ?? undefined);
  const full = atCap && !checked;
  return (
    <label
      className="flex min-h-[50px] cursor-pointer items-center gap-2.5 border-b border-border/70 py-1.5 transition-colors hover:bg-accent"
      data-testid="run-result-row"
    >
      <Checkbox
        className="shrink-0"
        aria-label={run.name}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(next) => (full ? onSwapIn() : onToggle(next === true))}
      />
      <span className="flex min-w-0 flex-1 flex-col gap-px overflow-hidden">
        <span className="truncate text-sm font-medium">{run.name}</span>
        <span className="flex min-w-0 items-baseline gap-1 text-xs text-muted-foreground">
          <span className="truncate">
            {[run.program, run.site].filter(Boolean).join(' · ') || 'No program'}
          </span>
          {duration !== '--' && <span className="shrink-0 tabular-nums">· {duration}</span>}
        </span>
        {factorValues && (
          <span className="wrap-break-word text-xs text-muted-foreground">{factorValues}</span>
        )}
      </span>
      <StatusBadge status={run.status} className="shrink-0" />
    </label>
  );
}

export function ResultsSkeleton() {
  return (
    <div aria-hidden="true" data-testid="add-runs-skeleton">
      {[0, 1, 2, 3, 4].map((row) => (
        <div key={row} className="flex min-h-[50px] items-center gap-2.5 border-b border-border/70">
          <span className="size-4 shrink-0 rounded bg-muted" />
          <span className="flex flex-1 flex-col gap-1.5">
            <span className="block h-[11px] w-40 rounded bg-muted" />
            <span className="block h-[9px] w-28 rounded bg-muted" />
          </span>
        </div>
      ))}
    </div>
  );
}
