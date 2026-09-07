'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';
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
import { designSelectClass } from '@/features/experiments/lib/design-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { useChartTheme } from '@/lib/chart-theme';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import {
  type ArtifactRendering,
  DEFAULT_RENDER_TIME_ZONE,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import {
  type ArtifactKindName,
  type ArtifactPreviewRead,
  type PreparationMode,
  RENDERER_PROFILE,
} from '@/lib/validation/artifacts.schema';
import { ArtifactEvidence } from './artifact-evidence';
import {
  type ArtifactDraft,
  buildArtifactSpec,
  emptyDraft,
} from '../lib/artifact-drafts';
import { KIND_DESCRIPTIONS, KIND_LABELS } from '../lib/artifact-display';
import { refusalMessage } from '../lib/artifact-refusals';
import { useArtifactCommand } from '../hooks/use-artifact-command';
import { useArtifactKinds } from '../hooks/use-artifacts';
import { KpiFields, MarkdownFields, ResponseTableFields, TimeseriesFields } from './artifact-form-fields';

const PREVIEW_RENDER: EvidenceRenderOptions = {
  width: 640,
  height: PANEL_CHART_HEIGHT_PX,
  locale: 'en-US',
  timeZone: DEFAULT_RENDER_TIME_ZONE,
  profile: RENDERER_PROFILE,
};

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

  return (
    <div>
      <label className="block text-sm">
        <span className="mb-1 block font-medium">Preparation</span>
        <select
          className={designSelectClass}
          value={asynchronous ? value : 'inline'}
          onChange={(event) => onChange(event.target.value as PreparationMode)}
        >
          <option value="inline">Prepare now</option>
          {asynchronous ? <option value="async">Prepare in the background</option> : null}
        </select>
      </label>
      {entry && !asynchronous ? (
        <p className="text-muted-foreground mt-1 text-xs">
          {KIND_LABELS[kind]} evidence is prepared inline; this kind has no background
          preparation.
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
  onSaved: (artifactId: string) => void;
  onCancel: () => void;
}) {
  const theme = useChartTheme();
  const [draft, setDraft] = useState<ArtifactDraft>(initial);
  const [preparation, setPreparation] = useState<PreparationMode>('inline');
  const [errors, setErrors] = useState<string[]>([]);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState<
    { read: ArtifactPreviewRead; rendering: ArtifactRendering | null; reason: string | null } | null
  >(null);
  const command = useArtifactCommand(null);

  const runPreview = useCallback(async () => {
    const built = buildArtifactSpec(draft);
    if (!built.valid) {
      setErrors(built.errors);
      setPreview(null);
      return;
    }
    setErrors([]);
    setPreviewError(null);
    setPreviewing(true);
    try {
      const read = await artifactsAPI.preview(built.spec);
      const result = renderStoredPayload(
        read.payload,
        draft.title.trim(),
        { ...PREVIEW_RENDER, theme },
        { profile: read.renderer_profile, build: read.renderer_build }
      );
      setPreview({
        read,
        rendering: result.supported ? result.rendering : null,
        reason: result.supported ? null : result.reason,
      });
    } catch (failure) {
      setPreview(null);
      setPreviewError(
        refusalMessage(
          failure,
          'This definition was refused: nothing was prepared. Check the selection and its budgets.'
        ) ?? 'The preview could not be prepared. Nothing was saved.'
      );
    } finally {
      setPreviewing(false);
    }
  }, [draft, theme]);

  const save = useCallback(async () => {
    const built = buildArtifactSpec(draft);
    if (!built.valid) {
      setErrors(built.errors);
      return;
    }
    setErrors([]);
    const receipt = await command.create(built.spec, preparation);
    if (receipt && receipt.result.kind === 'artifact') onSaved(receipt.result.id);
  }, [command, draft, onSaved, preparation]);

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label className="block text-sm">
            <span className="mb-1 block font-medium">Kind</span>
            <select
              className={designSelectClass}
              value={draft.kind}
              onChange={(event) => {
                setDraft(emptyDraft(event.target.value as ArtifactKindName));
                setPreview(null);
                setErrors([]);
              }}
            >
              {(Object.keys(KIND_LABELS) as ArtifactKindName[]).map((kind) => (
                <option key={kind} value={kind}>
                  {KIND_LABELS[kind]}
                </option>
              ))}
            </select>
          </label>
          <p className="text-muted-foreground mt-1 text-xs">{KIND_DESCRIPTIONS[draft.kind]}</p>
        </div>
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
              Change the selection or save it knowing the artifact records the settings shown
              above, not the ones this view is using.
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

      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" onClick={() => void runPreview()} disabled={previewing}>
          {previewing ? 'Preparing preview…' : 'Preview'}
        </Button>
        <Button type="button" onClick={() => void save()} disabled={command.busy}>
          {command.busy ? 'Saving…' : 'Save artifact'}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>

      {preview ? (
        <section aria-label="Preview" className="space-y-3 border-t pt-4">
          <p className="text-muted-foreground text-xs">
            Prepared {preview.read.payload_bytes} bytes under renderer{' '}
            {preview.read.renderer_profile} / {preview.read.renderer_build}. No artifact,
            version or materialization exists yet.
          </p>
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
  const router = useRouter();
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="cta">New artifact</Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90svh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>New artifact</DialogTitle>
          <DialogDescription>
            Every kind saves the exact evidence it was captured from. Preview before saving.
          </DialogDescription>
        </DialogHeader>
        <ArtifactEditor
          initial={emptyDraft('timeseries:v1')}
          onSaved={(id) => {
            setOpen(false);
            router.push(`/artifacts/${id}`);
          }}
          onCancel={() => setOpen(false)}
        />
        <DialogFooter />
      </DialogContent>
    </Dialog>
  );
}
