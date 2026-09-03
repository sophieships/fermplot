import * as React from 'react';

import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

interface PageHeaderProps extends Omit<React.ComponentProps<'div'>, 'title'> {
  title: React.ReactNode;
  description?: React.ReactNode;
  titleAside?: React.ReactNode;
  titleProps?: React.ComponentProps<'h1'> & { 'data-testid'?: string };
  actions?: React.ReactNode;
  children?: React.ReactNode;
}

/** Counts `<Button variant="cta">` elements in `node`, recursively, matched on element type. */
function countCtaButtons(node: React.ReactNode): number {
  let count = 0;
  React.Children.forEach(node, (child) => {
    if (!React.isValidElement(child)) return;
    const props = child.props as { variant?: string; children?: React.ReactNode };
    if (child.type === Button && props.variant === 'cta') count += 1;
    count += countCtaButtons(props.children);
  });
  return count;
}

/**
 * The title row every workspace route uses. Two `<Button variant="cta">` actions throw
 * outside production.
 */
export function PageHeader({
  title,
  description,
  titleAside,
  titleProps,
  actions,
  children,
  className,
  ...props
}: PageHeaderProps): React.ReactElement {
  if (process.env.NODE_ENV !== 'production') {
    const ctaCount = countCtaButtons(actions);
    if (ctaCount > 1) {
      throw new Error(
        `PageHeader: a screen may show one <Button variant="cta">, found ${ctaCount}. ` +
          'Make the others default, secondary, outline or destructive.'
      );
    }
  }

  const { className: titleClassName, ...restTitleProps } = titleProps ?? {};

  return (
    <div
      data-slot="page-header"
      className={cn(
        'flex min-w-0 flex-wrap items-start justify-between gap-x-4 gap-y-3',
        className
      )}
      {...props}
    >
      {/* basis-64: flex-wrap sizes on hypothetical main sizes, so with no basis the flex-1 title
          column shrank to one character wide at 375px instead of wrapping the actions. */}
      <div className="min-w-0 flex-1 basis-64">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <h1
            className={cn(
              'min-w-0 max-w-full text-2xl font-semibold tracking-tight break-words [overflow-wrap:anywhere]',
              titleClassName
            )}
            {...restTitleProps}
          >
            {title}
          </h1>
          {titleAside}
        </div>
        {description ? (
          <p className="text-muted-foreground mt-1 max-w-prose text-sm">{description}</p>
        ) : null}
        {children}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
