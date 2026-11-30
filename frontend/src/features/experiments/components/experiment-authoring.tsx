'use client';

import { useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import type { ExperimentDetail } from '@/lib/api/endpoints/experiments';
import { isExperimentEditable } from '@/lib/validation/experiments.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { type EditorRecovery, ExperimentMetadataForm } from './experiment-metadata-form';

function AuthoringSession({
  experiment,
  writeUnavailableReason,
}: {
  experiment?: ExperimentDetail;
  writeUnavailableReason: string | null;
}) {
  const { principal, scopeKey, isSwitching } = useCurrentUser();
  const [open, setOpen] = useState(false);
  const recovery = useRef<EditorRecovery | null>(null);
  function dismiss() {
    if (!recovery.current?.pending) recovery.current = null;
    setOpen(false);
  }
  function finish() {
    recovery.current = null;
    setOpen(false);
  }
  const role = principal?.active_workspace?.role;
  if (isSwitching) return null;
  const editable = !experiment || isExperimentEditable(experiment);
  if (!editable)
    return (
      <p className="text-muted-foreground text-xs">
        {experiment.status === 'legacy'
          ? 'An administrator must classify this legacy experiment before metadata can be edited.'
          : experiment.status === 'completed'
            ? 'Completed experiment metadata is read-only.'
            : experiment.status === 'archived'
              ? 'Archived experiment metadata is read-only.'
              : 'Experiment metadata is read-only.'}
      </p>
    );
  if (!role || !['scientist', 'admin'].includes(role)) return null;
  return (
    <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : dismiss())}>
      <DialogTrigger asChild>
        <Button
          size="sm"
          disabled={Boolean(writeUnavailableReason)}
          variant={experiment ? 'outline' : 'default'}
        >
          {recovery.current?.pending
            ? 'Recover saved request'
            : experiment
              ? 'Edit metadata'
              : 'New experiment'}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl"
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogHeader>
          <DialogTitle>{experiment ? 'Edit experiment metadata' : 'New experiment'}</DialogTitle>
          <DialogDescription className="sr-only">
            {experiment ? 'Edit experiment metadata' : 'Create a planned experiment'}
          </DialogDescription>
        </DialogHeader>
        {open && (
          <ExperimentMetadataForm
            key={scopeKey}
            experiment={experiment}
            recovery={recovery}
            writeUnavailableReason={writeUnavailableReason}
            onClose={finish}
            onDismiss={dismiss}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

export function ExperimentAuthoring({ experiment }: { experiment?: ExperimentDetail }) {
  const { scopeKey, principal, isSwitching } = useCurrentUser();
  const capabilities = useSessionCapabilities();
  const operation = experiment ? 'experiments.update' : 'experiments.create';
  const allowed = capabilities.can(operation);
  if (isSwitching) return null;
  if (!capabilities.retains(operation)) return null;
  return (
    <AuthoringSession
      key={`${scopeKey}:${principal?.active_workspace?.role}`}
      experiment={experiment}
      writeUnavailableReason={allowed ? null : capabilities.writeUnavailableReason}
    />
  );
}
