import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import type * as React from 'react';

import type { RunStatus } from '@/features/runs/types';
import { QUALITY_META, runStatusMeta, type StatusMeta } from '@/lib/status';
import { cn } from '@/lib/utils';
import type { Quality } from '@/lib/validation/common.schema';

const badgeVariants = cva(
  'inline-flex items-center justify-center rounded-md border px-2 py-0.5 text-xs font-medium w-fit whitespace-nowrap shrink-0 [&>svg]:size-3 gap-1 [&>svg]:pointer-events-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive transition-[color,box-shadow] overflow-hidden',
  {
    variants: {
      variant: {
        default: 'border-transparent bg-primary text-primary-foreground [a&]:hover:bg-primary/90',
        secondary:
          'border-transparent bg-secondary text-secondary-foreground [a&]:hover:bg-secondary/90',
        destructive:
          'border-transparent bg-destructive text-white [a&]:hover:bg-destructive/90 focus-visible:ring-destructive/20 dark:focus-visible:ring-destructive/40 dark:bg-destructive/60',
        outline: 'text-foreground [a&]:hover:bg-accent [a&]:hover:text-accent-foreground',
        // Shape only. The colour of a state is not a decision this file gets to make —
        // StatusBadge/QualityBadge below read it from lib/status.ts, the one map.
        status: 'gap-1.5',
        quality: 'gap-1.5',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  }
);

function Badge({
  className,
  variant,
  asChild = false,
  ...props
}: React.ComponentProps<'span'> & VariantProps<typeof badgeVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : 'span';

  return (
    <Comp data-slot="badge" className={cn(badgeVariants({ variant }), className)} {...props} />
  );
}

/** The border a state wears: dashed while it is not yet a real record, solid once it is. */
function borderClass(meta: StatusMeta): string {
  return meta.border === 'dashed' ? 'border-dashed border-current/45' : 'border-current/25';
}

/**
 * A run status as a pill: always the human label, never the raw enum.
 *
 * Accepts a bare string because several render paths hold `run.status` before it has been
 * narrowed; an unrecognized value falls back to the neutral token rather than disappearing.
 */
function StatusBadge({
  status,
  className,
  ...props
}: Omit<React.ComponentProps<typeof Badge>, 'variant' | 'children'> & {
  status: RunStatus | string;
}) {
  const meta = runStatusMeta(status);
  return (
    <Badge
      variant="status"
      className={cn(meta.textClass, meta.bgClass, borderClass(meta), className)}
      {...props}
    >
      {meta.label}
    </Badge>
  );
}

/**
 * A data-quality flag as a pill.
 *
 * The glyph is `aria-hidden` and the label carries the meaning, so the flag survives both
 * colour-blindness and a screen reader — colour is never the only encoding.
 */
function QualityBadge({
  quality,
  className,
  ...props
}: Omit<React.ComponentProps<typeof Badge>, 'variant' | 'children'> & { quality: Quality }) {
  const meta = QUALITY_META[quality];
  return (
    <Badge
      variant="quality"
      className={cn(meta.textClass, meta.bgClass, 'border-current/25', className)}
      {...props}
    >
      <span aria-hidden="true">{meta.glyph}</span>
      {meta.label}
    </Badge>
  );
}

export { Badge, badgeVariants, QualityBadge, StatusBadge };
