import { cva, type VariantProps } from 'class-variance-authority';
import type * as React from 'react';

import { cn } from '@/lib/utils';

/**
 * The four semantic tones, each on its own tint. Foreground and tint are a validated pair
 * (>= 4.5:1), so body copy inside an alert inherits `text-current` and stays readable.
 *
 * There is deliberately no orange tone: `--event` / `--cta` belong to run events and the one
 * primary CTA on a screen, never to a warning.
 */
const alertVariants = cva(
  'relative grid w-full grid-cols-[0_1fr] items-start gap-y-0.5 rounded-lg border px-4 py-3 text-sm has-[>svg]:grid-cols-[calc(var(--spacing)*4)_1fr] has-[>svg]:gap-x-3 [&>svg]:size-4 [&>svg]:translate-y-0.5 [&>svg]:text-current',
  {
    variants: {
      variant: {
        info: 'border-info/30 bg-info-bg text-info',
        warning: 'border-warning/30 bg-warning-bg text-warning',
        success: 'border-success/30 bg-success-bg text-success',
        error: 'border-error/30 bg-error-bg text-error',
      },
    },
    defaultVariants: {
      variant: 'info',
    },
  }
);

/**
 * A banner that announces itself.
 *
 * An error interrupts (`role="alert"`, assertive); every other tone waits for a pause
 * (`role="status"`, polite). Pass `role` explicitly to override — a purely decorative
 * restatement of visible text should not be announced twice.
 *
 * An icon is the optional first child: `<Alert variant="warning"><IconAlertTriangle />…</Alert>`
 * — the grid reserves its column only when one is present.
 */
function Alert({
  className,
  variant = 'info',
  role,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof alertVariants>) {
  return (
    <div
      data-slot="alert"
      role={role ?? (variant === 'error' ? 'alert' : 'status')}
      className={cn(alertVariants({ variant }), className)}
      {...props}
    />
  );
}

function AlertTitle({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="alert-title"
      className={cn('col-start-2 min-h-4 font-medium tracking-tight', className)}
      {...props}
    />
  );
}

function AlertDescription({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="alert-description"
      className={cn(
        'col-start-2 grid justify-items-start gap-1 text-sm [&_p]:leading-relaxed',
        className
      )}
      {...props}
    />
  );
}

export { Alert, AlertDescription, AlertTitle, alertVariants };
