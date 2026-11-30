'use client';

import { useEffect, useId, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useExperimentList } from '@/features/experiments/hooks/use-experiment-list';
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { experimentDisplayName } from '@/features/experiments/lib/experiment-utils';
import { COMMON_TIMEZONES } from '@/features/upload/components/upload-read-options';
import { readStored, signedInStorageKey, writeStored } from '@/lib/storage';
import { useCurrentUser } from '@/providers/auth-provider';
import type { BatchPlan } from '../hooks/use-batch-plan';
import { compileTemplate } from '../lib/file-name-template';

const TEMPLATE_FORMAT = '{run} is the run name and {skip} matches anything, as in {run}_{skip}.csv';

export function ZoneOptions({ current }: { current: string | null }) {
  const listed = COMMON_TIMEZONES.some((zone) => zone.value === current);
  return (
    <>
      {current && !listed && <option value={current}>{current}</option>}
      {COMMON_TIMEZONES.map(({ value, label }) => (
        <option key={value} value={value}>
          {label}
        </option>
      ))}
    </>
  );
}

/** Fills the batch's destinations from a file-name template or a CSV, and sets its study and zone. */
export function BatchControls({
  plan,
  profileId,
  disabled,
}: {
  plan: BatchPlan;
  profileId: string;
  disabled: boolean;
}) {
  const id = useId();
  const { scopeKey } = useCurrentUser();
  const key = signedInStorageKey(scopeKey, `batch-template.${profileId}`);
  const [template, setTemplate] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => setTemplate(readStored(key) ?? ''), [key]);
  const studies = useExperimentList({ limit: 200, offset: 0 });
  const busy = disabled || plan.filling;
  const fill = () => {
    const matcher = compileTemplate(template.trim());
    setProblem(typeof matcher === 'string' ? matcher : null);
    if (typeof matcher === 'string') return;
    writeStored(key, template.trim());
    void plan.fillFromTemplate(matcher);
  };
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="space-y-1">
        <Label htmlFor={`${id}-template`}>File-name template</Label>
        <div className="flex gap-2">
          <Input
            id={`${id}-template`}
            value={template}
            disabled={busy}
            aria-describedby={`${id}-format`}
            onChange={(event) => setTemplate(event.target.value)}
            className="h-9 font-mono"
          />
          <Button
            type="button"
            variant="outline"
            disabled={busy || !template.trim()}
            onClick={fill}
          >
            Fill
          </Button>
        </div>
        <p id={`${id}-format`} className={problem ? 'text-destructive text-xs' : 'text-xs'}>
          {problem ?? TEMPLATE_FORMAT}
        </p>
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${id}-csv`}>Fill from CSV</Label>
        <Input
          id={`${id}-csv`}
          type="file"
          accept=".csv,text/csv"
          disabled={busy}
          aria-describedby={`${id}-columns`}
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = '';
            if (file) void plan.fillFromCsv(file);
          }}
        />
        <p id={`${id}-columns`} className="text-xs">
          Columns: file name, run, study (optional)
        </p>
      </div>
      <div className="space-y-1">
        <Label htmlFor={`${id}-study`}>Study</Label>
        <select
          id={`${id}-study`}
          className={designSelectClass}
          value={plan.study ?? ''}
          disabled={disabled}
          onChange={(event) => plan.setStudy(event.target.value || null)}
        >
          <option value="">None</option>
          {studies.data?.experiments.map((study) => (
            <option key={study.id} value={study.id}>
              {experimentDisplayName(study)}
            </option>
          ))}
        </select>
      </div>
      {plan.zone !== null && (
        <div className="space-y-1">
          <Label htmlFor={`${id}-zone`}>Timezone</Label>
          <select
            id={`${id}-zone`}
            className={designSelectClass}
            value={plan.zone}
            disabled={disabled}
            onChange={(event) => plan.setZone(event.target.value)}
          >
            {plan.zone === '' && (
              <option value="" disabled>
                Choose a timezone
              </option>
            )}
            <ZoneOptions current={plan.zone} />
          </select>
        </div>
      )}
      {plan.fillError && (
        <Alert variant="error" className="md:col-span-2">
          <AlertDescription>{plan.fillError}</AlertDescription>
        </Alert>
      )}
    </div>
  );
}
