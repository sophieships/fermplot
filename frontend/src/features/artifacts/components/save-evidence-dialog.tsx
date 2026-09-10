'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { AddToBoard } from '@/features/boards/components/add-to-board';
import { ArtifactEditor } from './artifact-authoring';
import type { EvidenceHandoff } from '../lib/save-evidence';

/**
 * Save what is on screen as an artifact. The handoff is built when the dialog opens, so
 * the definition carries the selection the reader is actually looking at.
 */
export function SaveEvidenceDialog({
  build,
  disabled,
  label = 'Save evidence',
}: {
  build: () => EvidenceHandoff | null;
  disabled?: boolean;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [handoff, setHandoff] = useState<EvidenceHandoff | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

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
        <Button variant="secondary" disabled={disabled}>
          {label}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Save evidence</DialogTitle>
          <DialogDescription>
            The definition below carries this view’s exact selection, acquisitions, frame and
            quality. Preview it before saving.
          </DialogDescription>
        </DialogHeader>
        {saved ? (
          <div className="space-y-3">
            <p className="text-sm">
              Saved.{' '}
              <a className="underline" href={`/artifacts/${saved}`}>
                Open the artifact
              </a>
              .
            </p>
            <AddToBoard artifactId={saved} />
          </div>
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
