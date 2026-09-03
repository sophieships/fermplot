'use client';

import * as CheckboxPrimitive from '@radix-ui/react-checkbox';
import { IconCheck } from '@tabler/icons-react';
import type * as React from 'react';

import { cn } from '@/lib/utils';

/** The box, shared by the control and `CheckboxGlyph`; keyed on `data-state` so a plain element can wear it. */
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
 * A non-control checkbox for a row that is already a control (a listbox option): a real
 * Checkbox there would be a button inside a button.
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
