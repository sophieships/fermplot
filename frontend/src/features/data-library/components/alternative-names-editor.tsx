'use client';

import { IconPlus, IconX } from '@tabler/icons-react';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useChipListEditor } from '../hooks/use-chip-list-editor';

interface AlternativeNamesEditorProps {
  value: string[];
  onChange: (names: string[]) => void;
}

export function AlternativeNamesEditor({ value, onChange }: AlternativeNamesEditorProps) {
  const [inputValue, setInputValue] = useState('');

  const { add, handleKeyDown, remove } = useChipListEditor({
    value,
    onChange,
    keyOf: (name) => name,
    draft: () => inputValue.trim() || null,
    clearDraft: () => setInputValue(''),
  });

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <Input
          type="text"
          placeholder="Add alternative name..."
          value={inputValue}
          onChange={(e) => setInputValue(e.target.value)}
          onKeyDown={handleKeyDown}
          className="flex-1"
        />
        <Button
          type="button"
          variant="outline"
          size="icon"
          onClick={add}
          disabled={!inputValue.trim()}
        >
          <IconPlus className="h-4 w-4" />
        </Button>
      </div>
      {value.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {value.map((name) => (
            <Badge key={name} variant="secondary" className="gap-1">
              {name}
              <button
                type="button"
                onClick={() => remove(name)}
                className="ml-1 hover:text-destructive"
              >
                <IconX className="h-3 w-3" />
              </button>
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}
