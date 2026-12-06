'use client';

import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { OptionSelect } from '@/components/option-select';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import type { ArtifactKindName, PreparationMode } from '@/lib/validation/artifacts.schema';
import { PREVIEW_RENDER, useArtifactPreview } from '../hooks/use-artifact-preview';
import { type SavedArtifact, useArtifactSave } from '../hooks/use-artifact-save';
import { useArtifactKinds } from '../hooks/use-artifacts';
import { KIND_LABELS } from '../lib/artifact-display';
import { type ArtifactDraft, buildArtifactSpec, emptyDraft } from '../lib/artifact-drafts';
import { ArtifactEvidence } from './artifact-evidence';
import {
  EffectsFields,
  KpiFields,
  MarkdownFields,
  ResponseTableFields,
  TimeseriesFields,
} from './artifact-form-fields';
import { SaveLinkFailedAlert } from './save-view-form';

/**
 * Preparation mode for one kind. Only a kind whose catalogue entry says so may be prepared
 * in a durable request, so the background option appears only where the server accepts it
 * rather than being offered and refused.
 */
export function PreparationSelect({
  kind,
  value,
  onChange,
}: {
  kind: ArtifactKindName;
  value: PreparationMode;
  onChange: (mode: PreparationMode) => void;
}) {
  const catalogue = useArtifactKinds();
  const entry = catalogue.data?.kinds.find((candidate) => candidate.kind === kind);
  const asynchronous = entry?.supports_async_preparation ?? false;

  useEffect(() => {
    if (!asynchronous && value === 'async') onChange('inline');
  }, [asynchronous, onChange, value]);

  if (kind === 'effects:v1') return null;

  return (
    <div>
      <label className="block text-sm">
        <span className="mb-1 block font-medium">Preparation</span>
        <OptionSelect
          value={asynchronous ? value : 'inline'}
          onChange={onChange}
          options={[
            { value: 'inline', label: 'Prepare now' },
            ...(asynchronous
              ? [{ value: 'async' as const, label: 'Prepare in the background' }]
              : []),
          ]}
        />
      </label>
      {entry && !asynchronous ? (
        <p className="text-muted-foreground mt-1 text-xs">
          {KIND_LABELS[kind]} artifacts cannot be prepared in the background.
        </p>
      ) : null}
    </div>
  );
}

export function ArtifactFormBody({
  draft,
  onChange,
}: {
  draft: ArtifactDraft;
  onChange: (draft: ArtifactDraft) => void;
}) {
  if (draft.kind === 'timeseries:v1') return <TimeseriesFields draft={draft} onChange={onChange} />;
  if (draft.kind === 'response_table:v1')
    return <ResponseTableFields draft={draft} onChange={onChange} />;
  if (draft.kind === 'effects:v1') return <EffectsFields draft={draft} onChange={onChange} />;
  if (draft.kind === 'kpi:v1') return <KpiFields draft={draft} onChange={onChange} />;
  return <MarkdownFields draft={draft} onChange={onChange} />;
}

/**
 * Author one artifact of one kind, preview it, then save it. `refusals` carries policies
 * a source selection could not express; they are shown, never silently dropped.
 */
export function ArtifactEditor({
  initial,
  refusals = [],
  onSaved,
  onCancel,
}: {
  initial: ArtifactDraft;
  refusals?: readonly string[];
  onSaved: (saved: SavedArtifact) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<ArtifactDraft>(initial);
  const [preparation, setPreparation] = useState<PreparationMode>('inline');
  const [errors, setErrors] = useState<string[]>([]);
  const built = useMemo(() => buildArtifactSpec(draft), [draft]);
  const current = built.valid ? built.spec : null;
  const { preview, error: previewError, busy: previewing, run } = useArtifactPreview(current);
  const command = useArtifactSave();

  const runPreview = useCallback(async () => {
    if (!built.valid) {
      setErrors(built.errors);
      return;
    }
    setErrors([]);
    await run(built.spec);
  }, [built, run]);

  const save = useCallback(async () => {
    if (!built.valid) {
      setErrors(built.errors);
      return;
    }
    setErrors([]);
    const saved = await command.save(built.spec, preparation);
    if (saved) onSaved(saved);
  }, [built, command, onSaved, preparation]);

  return (
    <div className="min-w-0 space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Kind</span>
          <OptionSelect
            value={draft.kind}
            onChange={(kind) => {
              setDraft(emptyDraft(kind));
              setErrors([]);
            }}
            options={(Object.keys(KIND_LABELS) as ArtifactKindName[]).map((kind) => ({
              value: kind,
              label: KIND_LABELS[kind],
            }))}
          />
        </label>
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Title</span>
          <Input
            value={draft.title}
            onChange={(event) => setDraft({ ...draft, title: event.target.value })}
          />
        </label>
      </div>

      <ArtifactFormBody draft={draft} onChange={setDraft} />

      <PreparationSelect kind={draft.kind} value={preparation} onChange={setPreparation} />

      {refusals.length > 0 ? (
        <Alert variant="warning">
          <AlertDescription>
            <p className="font-medium">
              This selection uses settings a saved artifact cannot express:
            </p>
            <ul className="mt-1 list-disc pl-5">
              {refusals.map((refusal) => (
                <li key={refusal}>{refusal}</li>
              ))}
            </ul>
            <p className="mt-1">
              Change the selection or save it knowing the artifact records the settings shown above,
              not the ones this view is using.
            </p>
          </AlertDescription>
        </Alert>
      ) : null}

      {errors.length > 0 ? (
        <Alert variant="error">
          <AlertDescription>
            <p className="font-medium">This definition is not complete:</p>
            <ul className="mt-1 list-disc pl-5">
              {errors.map((error) => (
                <li key={error}>{error}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      ) : null}

      {previewError ? (
        <Alert variant="error">
          <AlertDescription>{previewError}</AlertDescription>
        </Alert>
      ) : null}

      {command.error ? (
        <Alert variant="error">
          <AlertDescription>{command.error}</AlertDescription>
        </Alert>
      ) : null}

      {command.linkFailed ? <SaveLinkFailedAlert /> : null}

      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          onClick={() => void runPreview()}
          disabled={previewing}
        >
          {previewing ? 'Preparing preview…' : 'Preview'}
        </Button>
        <Button
          type="button"
          onClick={() => void save()}
          disabled={command.busy || command.committed}
        >
          {command.busy ? 'Saving…' : 'Save artifact'}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>

      {preview ? (
        <section aria-label="Preview" className="space-y-3 border-t pt-4">
          <p className="text-muted-foreground text-xs">Nothing is saved yet.</p>
          {preview.rendering ? (
            <ArtifactEvidence rendering={preview.rendering} render={PREVIEW_RENDER} />
          ) : (
            <Alert variant="error">
              <AlertDescription>{preview.reason}</AlertDescription>
            </Alert>
          )}
        </section>
      ) : null}
    </div>
  );
}

export function ArtifactAuthoring() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="cta">New artifact</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>New artifact</DialogTitle>
          <DialogDescription className="sr-only">
            Form to define and save a new artifact.
          </DialogDescription>
        </DialogHeader>
        <ArtifactEditor
          initial={emptyDraft('timeseries:v1')}
          onSaved={({ artifactId }) => {
            setOpen(false);
            void navigate({ to: '/artifacts/$id', params: { id: artifactId } });
          }}
          onCancel={() => setOpen(false)}
        />
        <DialogFooter />
      </DialogContent>
    </Dialog>
  );
}
