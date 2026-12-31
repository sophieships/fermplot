import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { RunIndex } from '../lib/batch-rows';

export function AssignRun({
  names,
  index,
  disabled,
  count,
  assign,
}: {
  names: string;
  index?: RunIndex;
  disabled: boolean;
  count: number;
  assign: (name: string, runId?: string) => void;
}) {
  const [value, setValue] = useState('');
  const name = value.trim();
  const runs = index?.get(name) ?? [];
  return (
    <fieldset className="flex flex-wrap gap-2" disabled={disabled || !index}>
      <legend className="mb-2 font-medium">Run for {count} selected</legend>
      <Input
        aria-label="Run for selected files"
        maxLength={255}
        list={names}
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
      {runs.length ? (
        runs.map((run) => (
          <Button key={run.id} size="sm" variant="outline" onClick={() => assign(run.name, run.id)}>
            Add selected to {run.name} · {run.createdAt?.slice(0, 10)}
            {runs.length > 1 && ' · ' + run.id}
          </Button>
        ))
      ) : (
        <Button size="sm" variant="outline" disabled={!name} onClick={() => assign(name)}>
          Assign selected to new run
        </Button>
      )}
    </fieldset>
  );
}
