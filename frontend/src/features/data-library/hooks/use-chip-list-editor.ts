'use client';

import type { KeyboardEvent } from 'react';

interface ChipListEditorOptions<T> {
  value: T[];
  onChange: (items: T[]) => void;
  keyOf: (item: T) => string;
  draft: () => T | null;
  clearDraft: () => void;
  afterRemove?: (items: T[]) => T[];
}

export function useChipListEditor<T>({
  value,
  onChange,
  keyOf,
  draft,
  clearDraft,
  afterRemove = (items) => items,
}: ChipListEditorOptions<T>) {
  const add = () => {
    const item = draft();
    if (item === null) return;
    const key = keyOf(item);
    if (value.some((existing) => keyOf(existing) === key)) return;
    onChange([...value, item]);
    clearDraft();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      add();
    }
  };

  const remove = (key: string) => {
    onChange(afterRemove(value.filter((item) => keyOf(item) !== key)));
  };

  return { add, handleKeyDown, remove };
}
