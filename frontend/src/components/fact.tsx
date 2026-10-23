import type * as React from 'react';
import { cn } from '@/lib/utils';

export function Fact({
  label,
  numeric = false,
  testId,
  children,
}: {
  label: string;
  numeric?: boolean;
  testId?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="min-w-0">
      <dt className="text-muted-foreground text-xs">{label}</dt>
      <dd
        className={cn(
          'mt-px min-w-0 text-sm break-words [overflow-wrap:anywhere]',
          numeric && 'font-mono tabular-nums'
        )}
        data-testid={testId}
      >
        {children}
      </dd>
    </div>
  );
}
