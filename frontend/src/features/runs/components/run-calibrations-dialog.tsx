'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { commandSignature } from '@/hooks/use-command-replay';
import { useReceiptCommand } from '@/hooks/use-receipt-command';
import { type DeclaredCalibration, runCalibrationsAPI } from '@/lib/api/endpoints/run-calibrations';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { useCurrentUser } from '@/providers/auth-provider';
import { runKeys } from '../lib/query-keys';
import { CALIBRATIONS_DENIED, commandRefusal } from '../lib/run-write';
import { CalibrationForm } from './calibration-form';

export function RunCalibrationsDialog({
  run,
  open,
  onOpenChange,
}: {
  run: RunDetail;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { scopeKey } = useCurrentUser();
  const [view, setView] = useState<Pick<DeclaredCalibration, 'metric'> | 'declare' | null>(null);
  const [declaring, setDeclaring] = useState(false);
  const queryKey = runKeys.calibrations(scopeKey, run.id);
  const declared = useQuery({
    queryKey,
    queryFn: ({ signal }) => runCalibrationsAPI.list(run.id, { signal }),
    enabled: open,
  });
  const command = useReceiptCommand({
    invalidate: [queryKey, runKeys.detail(scopeKey, run.id)],
    refusal: commandRefusal(CALIBRATIONS_DENIED),
  });
  const removing = view === 'declare' ? null : view;

  function changeOpen(next: boolean) {
    if (declaring || command.busy) return;
    setView(null);
    command.reset();
    onOpenChange(next);
  }

  async function remove(metricId: string) {
    const receipt = await command.run(
      commandSignature('run.calibration.remove', [run.id, metricId]),
      (key) => runCalibrationsAPI.remove(run.id, metricId, key)
    );
    if (receipt) setView(null);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] grid-rows-[auto_minmax(0,1fr)] overflow-hidden">
        <DialogHeader className="px-6 sm:pl-0">
          <DialogTitle>
            {removing
              ? `Remove ${removing.metric.name} calibration?`
              : view === 'declare'
                ? 'Declare calibration'
                : 'Calibrations'}
          </DialogTitle>
          <DialogDescription className="sr-only">
            View or change this run&apos;s optical density calibrations.
          </DialogDescription>
        </DialogHeader>
        <div className="-m-1 grid gap-4 overflow-y-auto p-1">
          {view === 'declare' ? (
            <CalibrationForm
              run={run}
              busy={declaring}
              onBusyChange={setDeclaring}
              onClose={() => setView(null)}
            />
          ) : removing ? (
            <>
              {command.error && (
                <p role="alert" className="text-sm text-destructive">
                  {command.error}
                </p>
              )}
              <DialogFooter>
                <Button variant="outline" disabled={command.busy} onClick={() => setView(null)}>
                  Cancel
                </Button>
                <Button
                  variant="destructive"
                  disabled={command.busy}
                  onClick={() => void remove(removing.metric.id)}
                >
                  Remove calibration
                </Button>
              </DialogFooter>
            </>
          ) : declared.data ? (
            <>
              {declared.error && (
                <LoadError error={declared.error} onRetry={() => void declared.refetch()} />
              )}
              {declared.data.calibrations.length > 0 && (
                <ul className="grid gap-3">
                  {declared.data.calibrations.map(({ id, metric, g_per_l_per_unit, note }) => (
                    <li key={id} className="grid gap-2 rounded-md border p-3 text-sm">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="min-w-0 font-medium wrap-anywhere">{metric.name}</h3>
                        <Button
                          size="sm"
                          variant="outline"
                          aria-label={`Remove ${metric.name} calibration`}
                          onClick={() => {
                            command.reset();
                            setView({ metric });
                          }}
                        >
                          Remove
                        </Button>
                      </div>
                      <p>{g_per_l_per_unit} g/L per unit</p>
                      <p className="wrap-anywhere whitespace-pre-wrap">{note}</p>
                    </li>
                  ))}
                </ul>
              )}
              <DialogFooter>
                <Button onClick={() => setView('declare')}>Declare calibration</Button>
              </DialogFooter>
            </>
          ) : declared.error ? (
            <LoadError error={declared.error} onRetry={() => void declared.refetch()} />
          ) : (
            <p role="status" className="text-sm text-muted-foreground">
              Loading calibrations…
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
