import { Link } from '@tanstack/react-router';
import { useEffect, useMemo, useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { dynamic } from '@/lib/dynamic';
import { PREVIEW_RENDER, useArtifactPreview } from '../hooks/use-artifact-preview';
import { type SavedArtifact, useArtifactSave } from '../hooks/use-artifact-save';
import { type ArtifactDraft, buildArtifactSpec } from '../lib/artifact-drafts';
import type { EvidenceSummary } from '../lib/save-evidence';
import { ArtifactEvidence, EvidenceNotices } from './artifact-evidence';

const ArtifactChartCanvas = dynamic(() => import('./artifact-chart-canvas'), {
  loading: () => <Skeleton className="h-44 w-full" />,
});

export function SaveLinkFailedAlert() {
  return (
    <Alert variant="warning">
      {/* eslint-disable-next-line no-restricted-syntax -- the save succeeded; this reports its follow-up link, not a query state. */}
      <AlertDescription>
        Saved, but the link could not be loaded.{' '}
        <Link className="underline" to="/artifacts">
          Open the Artifacts page
        </Link>
      </AlertDescription>
    </Alert>
  );
}

function NameList({ label, names }: { label: string; names: readonly string[] }) {
  return (
    <div>
      <dt className="text-muted-foreground text-xs">
        {label} ({names.length})
      </dt>
      <dd className="mt-1 flex flex-wrap gap-1">
        {names.map((name, index) => (
          <Badge key={`${index}:${name}`} variant="outline">
            {name}
          </Badge>
        ))}
      </dd>
    </div>
  );
}

/** Why the form must stay: a save is running, or one may have been applied. */
export type PendingSave = 'running' | 'unsettled' | null;

/**
 * Save a view as an artifact: the title is the only input. The definition comes from the
 * view and is shown by name, so what is saved cannot differ from what is on screen.
 */
export function SaveViewForm({
  initial,
  summary,
  refusals,
  saveLabel,
  onSaved,
  onPending,
  onCancel,
}: {
  initial: ArtifactDraft;
  summary: EvidenceSummary;
  refusals: readonly string[];
  saveLabel: string;
  onSaved: (saved: SavedArtifact) => void;
  onPending: (pending: PendingSave) => void;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(initial.title);
  const built = useMemo(() => buildArtifactSpec({ ...initial, title }), [initial, title]);
  // The server recomputes a treatment comparison, so its result is reviewed before Save opens.
  // Its preview keeps the first title: retitling changes no result.
  const reviewFirst = initial.kind === 'treatment_comparison:v1';
  const reviewed = useMemo(
    () => (reviewFirst ? buildArtifactSpec(initial) : null),
    [initial, reviewFirst]
  );
  const [errors, setErrors] = useState<string[]>(
    reviewed && !reviewed.valid ? reviewed.errors : []
  );
  const previewed = reviewed ?? built;
  const {
    preview,
    error: previewError,
    busy: previewing,
    run,
  } = useArtifactPreview(previewed.valid ? previewed.spec : null);
  const command = useArtifactSave();

  useEffect(() => {
    if (reviewed?.valid) void run(reviewed.spec);
  }, [reviewed, run]);

  const unsettled = command.committed || command.uncertain ? 'unsettled' : null;
  const pending = command.busy ? 'running' : unsettled;
  useEffect(() => {
    onPending(pending);
    return () => onPending(null);
  }, [pending, onPending]);

  const titled = title.trim().length > 0;
  // An edited title would be sent as a second save instead of a retry of the first.
  const titleLocked = command.busy || command.uncertain;

  const build = () => {
    setErrors(built.valid ? [] : built.errors);
    return built.valid ? built.spec : null;
  };

  const runPreview = async () => {
    const spec = reviewed?.valid ? reviewed.spec : build();
    if (spec) await run(spec);
  };

  const save = async () => {
    const spec = build();
    if (!spec) return;
    const saved = await command.save(spec);
    if (saved) onSaved(saved);
  };

  return (
    <div className="grid min-w-0 gap-6 lg:grid-cols-[minmax(0,1fr)_40rem]">
      <div className="min-w-0 space-y-4">
        <label className="block text-sm">
          <span className="mb-1 block font-medium">Title</span>
          <Input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            disabled={titleLocked}
          />
        </label>

        <dl aria-label="What will be saved" className="space-y-3 text-sm">
          {summary.treatments && <NameList label="Treatments" names={summary.treatments} />}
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
          {summary.settings?.map(({ label, value }) => (
            <div key={label}>
              <dt className="text-muted-foreground text-xs">{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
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

        {command.linkFailed ? <SaveLinkFailedAlert /> : null}

        {[...errors, previewError, command.error]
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
        {preview?.rendering?.treatmentComparison ? (
          <ArtifactEvidence rendering={preview.rendering} render={PREVIEW_RENDER} reading />
        ) : preview?.rendering ? (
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
              disabled={previewing || (!reviewFirst && !titled)}
            >
              {previewing ? 'Preparing preview…' : 'Preview'}
            </Button>
          </div>
        )}
      </section>

      <div className="flex justify-end gap-2 lg:col-span-2">
        <Button type="button" variant="ghost" onClick={onCancel} disabled={command.busy}>
          Cancel
        </Button>
        <Button
          type="button"
          onClick={() => void save()}
          disabled={
            command.busy || command.committed || !titled || (reviewFirst && !preview?.rendering)
          }
        >
          {command.busy ? 'Saving…' : saveLabel}
        </Button>
      </div>
    </div>
  );
}
