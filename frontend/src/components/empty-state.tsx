import type { Icon } from '@tabler/icons-react';
import type * as React from 'react';

import { cn } from '@/lib/utils';

interface EmptyStateProps extends React.ComponentProps<'div'> {
  /** A tabler icon naming the thing that is missing. */
  icon?: Icon;
  /** What is not here — "No runs yet", not "Empty". */
  title: string;
  /** One sentence: why it is empty, or what fills it. */
  description: React.ReactNode;
  /** The single way out, when there is one. */
  action?: React.ReactNode;
  /**
   * Between the sentence and the action: the onboarding step cards, and nothing that
   * competes with the action for the reader's next move.
   */
  children?: React.ReactNode;
}

/**
 * The shape every empty surface takes: an icon, a title, one sentence, at most one action.
 *
 * Each list used to draw its own — different icon sizes, different paddings, some with two
 * buttons and a numbered onboarding list, some with a bare grey sentence — so "there is
 * nothing here" read as a different kind of event on every screen. The action stays
 * optional and singular: an empty state that offers two next steps is a menu, and the
 * reader has to decide something before they have seen anything.
 */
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
        <p className="text-muted-foreground mx-auto max-w-md text-sm text-balance">{description}</p>
      </div>
      {children}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}
