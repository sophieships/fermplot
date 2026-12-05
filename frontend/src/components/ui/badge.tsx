import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import type * as React from 'react';

import type { RunStatus } from '@/lib/run-status';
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
        status: 'gap-1.5',
        quality: 'gap-1.5',
      },
      tone: {
        neutral: 'text-status-neutral bg-status-neutral-bg border-current/25',
        success: 'text-success bg-success-bg border-current/25',
        caution: 'text-warning bg-warning-bg border-current/25',
        blocked: 'text-error bg-error-bg border-current/25',
      },
      size: {
        default: '',
        sm: 'h-5 py-0',
      },
      labelCase: {
        capitalize: 'capitalize',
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
  tone,
  size,
  labelCase,
  asChild = false,
  ...props
}: React.ComponentProps<'span'> & VariantProps<typeof badgeVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : 'span';

  return (
    <Comp
      data-slot="badge"
      className={cn(badgeVariants({ variant, tone, size, labelCase }), className)}
      {...props}
    />
  );
}

function borderClass(meta: StatusMeta): string {
  return meta.border === 'dashed' ? 'border-dashed border-current/45' : 'border-current/25';
}

/** A status pill for any `StatusMeta` row from `lib/status.ts`. */
function StatusMetaBadge({
  meta,
  className,
  ...props
}: Omit<React.ComponentProps<typeof Badge>, 'variant' | 'children'> & { meta: StatusMeta }) {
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

/** A run status pill. Accepts a bare string; an unknown value falls back to the neutral token. */
function StatusBadge({
  status,
  ...props
}: Omit<React.ComponentProps<typeof StatusMetaBadge>, 'meta'> & {
  status: RunStatus | string;
}) {
  return <StatusMetaBadge meta={runStatusMeta(status)} {...props} />;
}

/** A data-quality flag pill; the label carries the meaning and the glyph is aria-hidden. */
function QualityBadge({
  quality,
  className,
  ...props
}: Omit<React.ComponentProps<typeof Badge>, 'variant' | 'children'> & { quality: string }) {
  if (!Object.hasOwn(QUALITY_META, quality)) {
    return (
      <Badge variant="secondary" className={className} {...props}>
        Unknown quality
      </Badge>
    );
  }
  const meta = QUALITY_META[quality as Quality];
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

export { Badge, QualityBadge, StatusBadge, StatusMetaBadge };
