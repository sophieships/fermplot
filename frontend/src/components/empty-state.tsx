import type { Icon } from '@tabler/icons-react';
import type * as React from 'react';

import { cn } from '@/lib/utils';

interface EmptyStateProps extends React.ComponentProps<'div'> {
  icon?: Icon;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  children?: React.ReactNode;
}

/** Empty surface: an icon, a title, at most one line of supporting copy, at most one action. */
export function EmptyState({
  icon: IconComponent,
  title,
  description,
  action,
  children,
  className,
  ...props
}: EmptyStateProps): React.ReactElement {
  return (
    <div
      data-slot="empty-state"
      className={cn(
        'flex flex-col items-center justify-center gap-3 px-4 py-12 text-center',
        className
      )}
      {...props}
    >
      {IconComponent ? (
        <IconComponent aria-hidden="true" className="text-muted-foreground size-10" />
      ) : null}
      <div className="space-y-1">
        <h3 className="text-base font-semibold">{title}</h3>
        {description ? (
          <p className="text-muted-foreground mx-auto max-w-md text-sm text-balance">
            {description}
          </p>
        ) : null}
      </div>
      {children}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}
