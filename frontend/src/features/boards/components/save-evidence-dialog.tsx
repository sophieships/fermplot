import { Link } from '@tanstack/react-router';
import { type ComponentType, useEffect, useId, useRef, useState } from 'react';
import { LoadError } from '@/components/load-error';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import type { SavedArtifact } from '@/features/artifacts/hooks/use-artifact-save';
import { isOpenRequest, useArtifactRequests } from '@/features/artifacts/hooks/use-artifacts';
import type { EvidenceHandoff } from '@/features/artifacts/lib/save-evidence';
import { AddToBoard } from '@/features/boards/components/add-to-board';
import { dynamic } from '@/lib/dynamic';
import { cn } from '@/lib/utils';
import { permitsWorkspaceWrite } from '@/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';

/** Radix focuses the first control only as a dialog opens, so a form loaded later does it here. */
function focusedOnLoad<P extends object>(Form: ComponentType<P>) {
  return function FocusedForm(props: P) {
    const ref = useRef<HTMLDivElement>(null);
    useEffect(() => {
      const form = ref.current;
      if (!form?.closest('[role="dialog"]')?.contains(document.activeElement)) return;
      const first = form.querySelector<HTMLElement>('input, button');
      first?.focus({ preventScroll: true });
      if (first instanceof HTMLInputElement) first.select();
    }, []);
    return (
      <div ref={ref} className="contents">
        <Form {...props} />
      </div>
    );
  };
}

const loading = () => <Skeleton className="h-80 w-full" />;
const ArtifactEditor = dynamic(
  () =>
    import('@/features/artifacts/components/artifact-authoring').then((module) =>
      focusedOnLoad(module.ArtifactEditor)
    ),
  { loading }
);
const SaveViewForm = dynamic(
  () =>
    import('@/features/artifacts/components/save-view-form').then((module) =>
      focusedOnLoad(module.SaveViewForm)
    ),
  { loading }
);

function preparationLine(
  saved: SavedArtifact,
  requests: ReturnType<typeof useArtifactRequests>
): string {
  if (saved.requestId === null) return 'Saved and prepared.';
  if (requests.isError) return 'Saved.';
  const request = requests.data?.items.find((item) => item.id === saved.requestId);
  if (!request || isOpenRequest(request)) {
    return 'Saved. Preparation is still running.';
  }
  if (request.state === 'succeeded') return 'Saved and prepared.';
  if (request.state === 'failed' || request.state === 'cancelled') {
    return 'Saved, but preparation did not finish. Open the artifact to prepare it again.';
  }
  return 'Saved. Preparation status unknown.';
}

function SavedNotice({ saved }: { saved: SavedArtifact }) {
  const requests = useArtifactRequests(saved.artifactId, saved.requestId !== null);
  return (
    <div className="space-y-3">
      <p className="text-sm" role="status">
        {preparationLine(saved, requests)}{' '}
        <Link className="underline" to="/artifacts/$id" params={{ id: saved.artifactId }}>
          Open artifact
        </Link>
      </p>
      {requests.isError ? (
        <LoadError error={requests.error} onRetry={() => void requests.refetch()} />
      ) : null}
      <AddToBoard artifactId={saved.artifactId} />
    </div>
  );
}

/**
 * Save what is on screen as an artifact. The handoff is built when the dialog opens, so
 * the definition carries the selection the reader is actually looking at.
 */
export function SaveEvidenceDialog({
  build,
  disabled,
  disabledReason,
  variant = 'secondary',
}: {
  build: () => EvidenceHandoff | null;
  disabled?: boolean;
  disabledReason?: string;
  variant?: 'default' | 'secondary';
}) {
  const disabledReasonId = useId();
  const [open, setOpen] = useState(false);
  const [handoff, setHandoff] = useState<EvidenceHandoff | null>(null);
  const [saved, setSaved] = useState<SavedArtifact | null>(null);
  const wide = handoff?.summary != null && saved === null;
  const { principal } = useCurrentUser();

  if (!permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician')) return null;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (next) {
          const built = build();
          if (!built) return;
          setHandoff(built);
          setSaved(null);
        }
        setOpen(next);
      }}
    >
      <DialogTrigger asChild>
        <Button
          variant={variant}
          disabled={disabled}
          aria-describedby={disabledReason ? disabledReasonId : undefined}
        >
          Save as artifact
        </Button>
      </DialogTrigger>
      {disabledReason && (
        // eslint-disable-next-line fermplot/no-helper-text -- Explains why Save as artifact is disabled.
        <DialogDescription id={disabledReasonId} className="basis-full sm:text-right">
          {disabledReason}
        </DialogDescription>
      )}
      <DialogContent
        className={cn('max-h-[90svh] overflow-y-auto', wide ? 'sm:max-w-5xl' : 'sm:max-w-3xl')}
      >
        <DialogHeader>
          <DialogTitle>Save as artifact</DialogTitle>
          <DialogDescription className="sr-only">
            Form to save this view as an artifact.
          </DialogDescription>
        </DialogHeader>
        {saved ? (
          <SavedNotice saved={saved} />
        ) : handoff?.summary ? (
          <SaveViewForm
            initial={handoff.draft}
            summary={handoff.summary}
            refusals={handoff.refusals}
            onSaved={setSaved}
            onCancel={() => setOpen(false)}
          />
        ) : handoff ? (
          <ArtifactEditor
            initial={handoff.draft}
            refusals={handoff.refusals}
            onSaved={setSaved}
            onCancel={() => setOpen(false)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
