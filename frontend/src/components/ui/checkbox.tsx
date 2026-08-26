'use client';

import * as CheckboxPrimitive from '@radix-ui/react-checkbox';
import { IconCheck } from '@tabler/icons-react';
import type * as React from 'react';

import { cn } from '@/lib/utils';

/**
 * The box itself, shared by the control and by the glyph a row draws in its place.
 *
 * `data-state` rather than `:checked`, so a plain element carrying the attribute wears the
 * same checked treatment the Radix root does — one definition of what a checkbox looks
 * like, in the file that owns it.
 */
const CHECKBOX_BOX =
  'peer border-input dark:bg-input/30 data-[state=checked]:bg-primary data-[state=checked]:text-primary-foreground dark:data-[state=checked]:bg-primary data-[state=checked]:border-primary focus-visible:border-ring focus-visible:ring-ring/50 aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive size-4 shrink-0 rounded-[4px] border shadow-xs transition-shadow outline-none focus-visible:ring-[3px] disabled:cursor-not-allowed disabled:opacity-50';

function Checkbox({ className, ...props }: React.ComponentProps<typeof CheckboxPrimitive.Root>) {
  return (
    <CheckboxPrimitive.Root
      data-slot="checkbox"
      className={cn(CHECKBOX_BOX, className)}
      {...props}
    >
      <CheckboxPrimitive.Indicator
        data-slot="checkbox-indicator"
        className="flex items-center justify-center text-current transition-none"
      >
        <IconCheck className="size-3.5" />
      </CheckboxPrimitive.Indicator>
    </CheckboxPrimitive.Root>
  );
}

/**
 * A checkbox that is not a control, for a row that already is one.
 *
 * A listbox option's state belongs on the option — `aria-selected` — and a real Checkbox
 * inside it would be a button inside a button, which is neither valid nor navigable. This
 * draws the same box and leaves the semantics to the row.
 */
function CheckboxGlyph({ checked, className }: { checked: boolean; className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-slot="checkbox-glyph"
      data-state={checked ? 'checked' : 'unchecked'}
      className={cn(CHECKBOX_BOX, 'flex items-center justify-center', className)}
    >
      {checked ? <IconCheck className="size-3.5" /> : null}
    </span>
  );
}

export { Checkbox, CheckboxGlyph };
