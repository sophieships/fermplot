import { cva, type VariantProps } from 'class-variance-authority';
import type * as React from 'react';

import { cn } from '@/lib/utils';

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
      size: {
        default: '',
        compact: 'px-3 py-2',
        sm: 'p-3',
        lg: 'p-4',
      },
      layout: {
        default: '',
        row: 'flex items-center gap-3',
      },
    },
    defaultVariants: {
      variant: 'info',
    },
  }
);

/**
 * The error tone uses `role="alert"`, the rest `role="status"`; pass `role` to override.
 * An icon is the optional first child.
 */
function Alert({
  className,
  variant = 'info',
  size,
  layout,
  role,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof alertVariants>) {
  return (
    <div
      data-slot="alert"
      role={role ?? (variant === 'error' ? 'alert' : 'status')}
      className={cn(alertVariants({ variant, size, layout }), className)}
      {...props}
    />
  );
}

const alertTitleVariants = cva('col-start-2 min-h-4 font-medium tracking-tight', {
  variants: {
    layout: {
      default: '',
      inline: 'flex items-center gap-2',
    },
  },
});

function AlertTitle({
  className,
  layout,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof alertTitleVariants>) {
  return (
    <div
      data-slot="alert-title"
      className={cn(alertTitleVariants({ layout }), className)}
      {...props}
    />
  );
}

const alertDescriptionVariants = cva(
  'col-start-2 grid justify-items-start gap-1 text-sm [&_p]:leading-relaxed',
  {
    variants: {
      layout: {
        default: '',
        inline: 'flex items-center gap-2',
        row: 'flex flex-wrap items-center gap-3',
        stack: 'block space-y-2',
      },
      size: {
        default: '',
        sm: 'text-xs',
      },
    },
  }
);

function AlertDescription({
  className,
  layout,
  size,
  ...props
}: React.ComponentProps<'div'> & VariantProps<typeof alertDescriptionVariants>) {
  return (
    <div
      data-slot="alert-description"
      className={cn(alertDescriptionVariants({ layout, size }), className)}
      {...props}
    />
  );
}

export { Alert, AlertDescription, AlertTitle };
