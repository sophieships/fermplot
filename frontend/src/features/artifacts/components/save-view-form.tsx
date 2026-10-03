'use client';

import { logError } from '@/lib/error-utils';

import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { useArtifactCommand } from '../hooks/use-artifact-command';
import { PREVIEW_RENDER, useArtifactPreview } from '../hooks/use-artifact-preview';
import { useArtifactKinds } from '../hooks/use-artifacts';
import { type ArtifactDraft, buildArtifactSpec } from '../lib/artifact-drafts';
import type { EvidenceSummary } from '../lib/save-evidence';
import { EvidenceNotices } from './artifact-evidence';

const ArtifactChartCanvas = dynamic(() => import('./artifact-chart-canvas'), {
  ssr: false,
  loading: () => <Skeleton className="h-44 w-full" />,
});

export interface SavedArtifact {
  artifactId: string;
  /** The background preparation request, or null when the artifact was prepared on save. */
  requestId: string | null;
}

function NameList({ label, names }: { label: string; names: readonly string[] }) {
  return (
    <div>
      <dt className="text-muted-foreground text-xs">
        {label} ({names.length})
      </dt>
      <dd className="mt-1 flex flex-wrap gap-1">
        {names.map((name, index) => (
          <Badge key={`${index}:${name}`} variant="outline" className="font-normal">
            {name}
          </Badge>
        ))}
      </dd>
    </div>
  );
}

/**
 * Save a view as an artifact: the title is the only input. The definition comes from the
 * view and is shown by name, so what is saved cannot differ from what is on screen.
 */
export function SaveViewForm({
  initial,
  summary,
  refusals,
  onSaved,
  onCancel,
}: {
  initial: ArtifactDraft;
  summary: EvidenceSummary;
  refusals: readonly string[];
  onSaved: (saved: SavedArtifact) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(initial.title);
  const [errors, setErrors] = useState<string[]>([]);
  const [saveLinkFailed, setSaveLinkFailed] = useState(false);
  const { preview, error: previewError, busy: previewing, run } = useArtifactPreview();
  const command = useArtifactCommand(null);
  // Preparation follows the catalogue, so a catalogue that did not load is not guessed at:
  // saving inline instead would quietly change how the artifact is built.
  const kinds = useArtifactKinds();
  const background =
    kinds.data?.kinds.find((entry) => entry.kind === initial.kind)?.supports_async_preparation ??
    false;

  const titled = title.trim().length > 0;

  const build = () => {
    const built = buildArtifactSpec({ ...initial, title });
    setErrors(built.valid ? [] : built.errors);
    return built.valid ? built.spec : null;
  };

  const runPreview = async () => {
    const spec = build();
    if (spec) await run(spec, title.trim());
  };

  // The receipt carries the preparation request, not the artifact, so a failed read of the
  // request leaves no link. The artifact is saved: pressing Save again would create a second one.
  const save = async () => {
    const spec = build();
    if (!spec) return;
    const receipt = await command.create(spec, background ? 'async' : 'inline');
    if (!receipt) return;
    if (receipt.result.kind === 'artifact') {
      onSaved({ artifactId: receipt.result.id, requestId: null });
      return;
    }
    try {
      const request = await artifactsAPI.request(receipt.result.id);
      onSaved({ artifactId: request.artifact_id, requestId: request.id });
    } catch (error) {
      logError(error);
      setSaveLinkFailed(true);
    }
  };

  return (
    <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_40rem]">
      <div className="min-w-0 space-y-4">
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Title</span>
          <Input value={title} onChange={(event) => setTitle(event.target.value)} />
        </label>

        <dl aria-label="What will be saved" className="space-y-3 text-sm">
          <NameList label="Runs" names={summary.runs} />
          <NameList label="Metrics" names={summary.metrics} />
          <div>
            <dt className="text-muted-foreground text-xs">Alignment</dt>
            <dd>{summary.alignment}</dd>
          </div>
          {summary.window ? (
            <div>
              <dt className="text-muted-foreground text-xs">Window</dt>
              <dd>{summary.window}</dd>
            </div>
          ) : null}
        </dl>

        {refusals.length > 0 ? (
          <Alert variant="warning">
            <AlertDescription>
              <ul className="list-disc pl-5">
                {refusals.map((refusal) => (
                  <li key={refusal}>{refusal}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        ) : null}

        {saveLinkFailed ? (
          <Alert variant="warning">
            <AlertDescription>
              Saved, but the link could not be loaded.{' '}
              <Link className="underline" href="/artifacts">
                Open the Artifacts page
              </Link>
            </AlertDescription>
          </Alert>
        ) : null}

        {[
          ...errors,
          previewError,
          command.error,
          kinds.isError ? 'This view cannot be saved: the server did not answer.' : null,
        ]
          .filter((message) => message !== null)
          .map((message) => (
            <Alert key={message} variant="error">
              <AlertDescription>{message}</AlertDescription>
            </Alert>
          ))}
      </div>

      <section
        aria-label="Preview"
        className="bg-muted/30 h-[28rem] min-w-0 overflow-y-auto rounded-md border p-3"
      >
        {preview?.rendering ? (
          <div className="space-y-4">
            <EvidenceNotices notices={preview.rendering.notices} />
            {preview.rendering.charts.map((chart) => (
              <figure key={chart.key} aria-label={`Chart: ${chart.metricName}`}>
                <figcaption className="text-sm font-medium">
                  {chart.metricName}
                  {chart.unit && !chart.metricName.includes(`(${chart.unit})`) ? (
                    <span className="text-muted-foreground ml-1 font-normal">({chart.unit})</span>
                  ) : null}
                </figcaption>
                <ArtifactChartCanvas chart={chart} render={PREVIEW_RENDER} />
              </figure>
            ))}
          </div>
        ) : (
          <div className="flex h-full flex-col items-center justify-center gap-3">
            {preview ? (
              <Alert variant="error">
                <AlertDescription>{preview.reason}</AlertDescription>
              </Alert>
            ) : null}
            <Button
              type="button"
              variant="outline"
              onClick={() => void runPreview()}
              disabled={previewing || !titled}
            >
              {previewing ? 'Preparing preview…' : 'Preview'}
            </Button>
          </div>
        )}
      </section>

      <div className="flex justify-end gap-2 lg:col-span-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          onClick={() => void save()}
          disabled={
            command.busy || kinds.isPending || kinds.isError || saveLinkFailed || !titled
          }
        >
          {command.busy ? 'Saving…' : 'Save'}
        </Button>
      </div>
    </div>
  );
}
