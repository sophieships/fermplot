'use client';

import type * as React from 'react';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { cn } from '@/lib/utils';

export interface SelectOption<T extends string> {
  value: T;
  label: React.ReactNode;
}

// Radix reserves the empty string for "nothing chosen", so an option whose value is ''
// ("any kind", "no citation") is keyed as this instead.
const EMPTY_OPTION = '__empty__';

/**
 * The design-system Select for a string value chosen from a fixed list. A value with no
 * matching option shows the placeholder, so an action picker can reset itself to ''.
 */
export function OptionSelect<T extends string>({
  value,
  onChange,
  options,
  placeholder,
  disabled,
  className,
  title,
  returnFocus = true,
  'aria-label': ariaLabel,
}: {
  value: T;
  onChange: (value: T) => void;
  options: readonly SelectOption<T>[];
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  title?: string;
  /** False when choosing moves focus elsewhere, so closing must not pull it back to the trigger. */
  returnFocus?: boolean;
  'aria-label'?: string;
}) {
  const key = (option: string) => (option === '' ? EMPTY_OPTION : option);
  const offersEmpty = options.some((option) => option.value === '');
  return (
    <Select
      value={value === '' && !offersEmpty ? '' : key(value)}
      onValueChange={(next) => onChange((next === EMPTY_OPTION ? '' : next) as T)}
      disabled={disabled}
    >
      <SelectTrigger
        className={cn('w-full min-w-0 bg-background', className)}
        aria-label={ariaLabel}
        title={title}
      >
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent
        onCloseAutoFocus={returnFocus ? undefined : (event) => event.preventDefault()}
      >
        {options.map((option) => (
          <SelectItem key={key(option.value)} value={key(option.value)}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
