import * as React from 'react';

import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

interface PageHeaderProps extends Omit<React.ComponentProps<'div'>, 'title'> {
  /** The page's name. Rendered as the route's only `<h1>`. */
  title: React.ReactNode;
  /** One line saying what the page is for. */
  description?: React.ReactNode;
  /** Status beside the title — a run's status badge, a count. Never an action. */
  titleAside?: React.ReactNode;
  /** Props merged onto the `<h1>`, for a page that needs to address its own title. */
  titleProps?: React.ComponentProps<'h1'> & { 'data-testid'?: string };
  /** The screen's actions. At most one of them may be `<Button variant="cta">`. */
  actions?: React.ReactNode;
  /** Anything that belongs under the title block — selection chips, filter summaries. */
  children?: React.ReactNode;
}

/**
 * How many of the elements in `node` are a `cta` Button.
 *
 * Matched on the element type rather than on the rendered class list: `variant="cta"` is a
 * prop of *this* Button, so a component that merely spells "cta" in a class name, and a
 * button from somewhere else entirely, are both correctly ignored. The walk is recursive
 * because an action is routinely wrapped — in a tooltip trigger, in a fragment.
 */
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
 * The title row every workspace route wears.
 *
 * One `<h1>`, one optional sentence under it, and one actions slot — so "what is this
 * screen and what do I do here" is answered in the same place and the same shape on every
 * route, rather than by each page's own hand-rolled flex row.
 *
 * Direction C allows a screen exactly one orange action, and the page header is the only
 * thing that may own it. That is enforced here rather than by review: passing two
 * `<Button variant="cta">` actions throws in development and in tests. In production the
 * check is skipped — a shipped page failing to render is worse than a second orange button.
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
      {/* `basis-64` is what makes the row wrap instead of squeezing: flex-wrap decides on
          hypothetical main sizes, so a title column with `flex-1 min-w-0` and no basis
          shrinks to nothing beside the actions rather than pushing them onto their own
          line. At 375 that rendered a run name one character wide, down the page. It
          grows past 16rem on every width where the actions do fit. */}
      <div className="min-w-0 flex-1 basis-64">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          {/* Run names are long, arbitrary and hyphen-free, so the title wraps inside its
              column instead of pushing the actions off the right edge. */}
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
