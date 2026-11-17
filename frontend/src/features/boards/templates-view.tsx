'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useId, useMemo, useState } from 'react';
import { PageContainer } from '@/components/page-container';
import { PageHeader } from '@/components/page-header';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { ArtifactEvidence } from '@/features/artifacts/components/artifact-evidence';
import {
  AcquisitionChecklist,
  ExperimentSelect,
  MetricSelect,
  ResponseSelect,
  RunChecklist,
  useExperimentResponses,
} from '@/features/artifacts/components/artifact-pickers';
import { KIND_LABELS } from '@/features/artifacts/lib/artifact-display';
import { designTextareaClass } from '@/features/experiments/lib/design-utils';
import { permitsWorkspaceWrite } from '@/features/runs/lib/workspace-role';
import { useCurrentUser } from '@/providers/auth-provider';
import { PANEL_CHART_HEIGHT_PX } from '@/components/charts/metric-panel-option';
import { templatesAPI } from '@/lib/api/endpoints/boards';
import { useChartTheme } from '@/lib/chart-theme';
import { getApiErrorMessage } from '@/lib/error-utils';
import {
  DEFAULT_RENDER_TIME_ZONE,
  type EvidenceRenderOptions,
} from '@/lib/render/artifact-rendering';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import { RENDERER_PROFILE } from '@/lib/validation/artifacts.schema';
import type {
  TemplatePreviewRead,
  TemplateRead,
  TemplateSlotRead,
  TemplateSlotType,
} from '@/lib/validation/artifact-templates.schema';
import { MODE_LABELS, SLOT_LABELS, refusalMessage } from './lib/board-display';
import {
  type SlotValues,
  buildBindings,
  emptyValues,
  isListSlot,
} from './lib/template-bindings';
import { useTemplates } from './hooks/use-boards';
import { useBoardCommand } from './hooks/use-board-command';

const PREVIEW_RENDER: EvidenceRenderOptions = {
  width: 640,
  height: PANEL_CHART_HEIGHT_PX,
  locale: 'en-US',
  timeZone: DEFAULT_RENDER_TIME_ZONE,
  profile: RENDERER_PROFILE,
};
const NOT_FOUND =
  'One bound run, experiment, metric or response is not visible in this workspace. Nothing was prepared and no board was created.';

function slotHint(slot: TemplateSlotRead): string {
  const bounds =
    slot.minimum !== null && slot.maximum !== null
      ? ` ${slot.minimum}–${slot.maximum} entries.`
      : slot.minimum !== null
        ? ` At least ${slot.minimum}.`
        : slot.maximum !== null
          ? ` At most ${slot.maximum}.`
          : '';
  const need = slot.required ? 'Required.' : 'Optional.';
  return isListSlot(slot) ? `${need}${bounds}` : need;
}

function citedTitles(template: TemplateRead, cites: readonly string[]): string {
  return cites
    .map((key) => template.items.find((entry) => entry.item_key === key)?.title ?? key)
    .join(' and ');
}

function boundValue(template: TemplateRead, values: SlotValues, type: TemplateSlotType): string {
  const slot = template.slots.find((entry) => entry.slot_type === type);
  return slot ? (values[slot.name] ?? '') : '';
}

function ResponseSlot({
  experimentId,
  value,
  onChange,
}: {
  experimentId: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const responses = useExperimentResponses(experimentId);
  return (
    <ResponseSelect
      responses={responses}
      emptyLabel="Select response"
      value={value}
      onChange={onChange}
    />
  );
}

function SlotField({
  slot,
  template,
  values,
  onChange,
}: {
  slot: TemplateSlotRead;
  template: TemplateRead;
  values: SlotValues;
  onChange: (patch: SlotValues) => void;
}) {
  const value = values[slot.name] ?? '';
  const set = (next: string) => onChange({ [slot.name]: next });
  const label = `${SLOT_LABELS[slot.slot_type]}${slot.required ? '' : ' (optional)'}`;

  if (slot.slot_type === 'run_ids')
    return <RunChecklist legend={label} hint={slotHint(slot)} value={value} onChange={set} />;
  if (slot.slot_type === 'acquisition_ids')
    return (
      <AcquisitionChecklist
        runIds={boundValue(template, values, 'run_ids')}
        value={value}
        onChange={set}
      />
    );

  // A response belongs to one experiment, so choosing another experiment clears it.
  const clearedResponses = Object.fromEntries(
    template.slots
      .filter((entry) => entry.slot_type === 'response_id')
      .map((entry) => [entry.name, ''])
  );
  return (
    <div>
      <label className="block text-sm">
        <span className="mb-1 block font-medium">{label}</span>
        {slot.slot_type === 'metric_id' ? (
          <MetricSelect value={value} onChange={set} />
        ) : slot.slot_type === 'experiment_id' ? (
          <ExperimentSelect
            value={value}
            onChange={(next) => onChange({ ...clearedResponses, [slot.name]: next })}
          />
        ) : slot.slot_type === 'response_id' ? (
          <ResponseSlot
            experimentId={boundValue(template, values, 'experiment_id')}
            value={value}
            onChange={set}
          />
        ) : slot.slot_type === 'text' ? (
          <textarea
            className={designTextareaClass}
            rows={5}
            value={value}
            onChange={(event) => set(event.target.value)}
          />
        ) : (
          <Input value={value} onChange={(event) => set(event.target.value)} />
        )}
      </label>
      <p className="text-muted-foreground mt-1 text-xs">{slotHint(slot)}</p>
    </div>
  );
}

function PreviewItem({
  item,
  template,
  capture,
}: {
  item: TemplatePreviewRead['items'][number];
  template: TemplateRead;
  capture: { profile: string; build: string };
}) {
  const theme = useChartTheme();
  const rendered = useMemo(() => {
    if (item.payload === null) return null;
    return renderStoredPayload(item.payload, item.title, { ...PREVIEW_RENDER, theme }, capture);
  }, [capture, item.payload, item.title, theme]);

  return (
    <section aria-label={`Prepared item: ${item.title}`} className="space-y-2 rounded-md border p-4">
      <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="font-medium">{item.title}</h3>
        <span className="text-muted-foreground text-xs">{KIND_LABELS[item.kind]}</span>
        <span className="text-muted-foreground text-xs">{item.payload_bytes} bytes</span>
      </header>
      {rendered?.supported ? (
        <ArtifactEvidence rendering={rendered.rendering} render={PREVIEW_RENDER} />
      ) : item.payload === null ? (
        <p className="text-sm">
          This narrative has no evidence yet: its citations resolve only once the template is
          instantiated. It will cite {citedTitles(template, item.cites)}.
        </p>
      ) : (
        <Alert variant="error">
          <AlertDescription>
            {rendered?.supported === false
              ? rendered.reason
              : 'This prepared payload cannot be rendered by this build.'}
          </AlertDescription>
        </Alert>
      )}
    </section>
  );
}

function TemplateBinder({ template }: { template: TemplateRead }) {
  const router = useRouter();
  const { principal } = useCurrentUser();
  const canCreate = permitsWorkspaceWrite(principal?.active_workspace?.role, 'technician');
  const command = useBoardCommand(null);
  const [values, setValues] = useState<SlotValues>(() => emptyValues(template));
  const [errors, setErrors] = useState<string[]>([]);
  const [failure, setFailure] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState<TemplatePreviewRead | null>(null);

  const runPreview = useCallback(async () => {
    const built = buildBindings(template, values);
    if (!built.complete) {
      setErrors(built.errors);
      setPreview(null);
      return;
    }
    setErrors([]);
    setFailure(null);
    setPreviewing(true);
    try {
      setPreview(await templatesAPI.preview(template.key, built.bindings));
    } catch (error) {
      setPreview(null);
      setFailure(
        refusalMessage(
          error,
          'The template could not be prepared. Nothing was prepared and no board was created.',
          NOT_FOUND
        )
      );
    } finally {
      setPreviewing(false);
    }
  }, [template, values]);

  const instantiate = useCallback(async () => {
    const built = buildBindings(template, values);
    if (!built.complete) {
      setErrors(built.errors);
      return;
    }
    setErrors([]);
    setFailure(null);
    const receipt = await command.instantiate(template.key, built.bindings);
    if (receipt) router.push(`/boards/${receipt.result.id}`);
  }, [command, router, template, values]);

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2">
        {template.slots.map((slot) => (
          <div key={slot.name} className={slot.slot_type === 'text' ? 'sm:col-span-2' : undefined}>
            <SlotField
              slot={slot}
              template={template}
              values={values}
              onChange={(patch) => setValues((current) => ({ ...current, ...patch }))}
            />
          </div>
        ))}
      </div>

      {errors.length > 0 ? (
        <Alert variant="error">
          <AlertDescription>
            <p className="font-medium">This binding is not complete:</p>
            <ul className="mt-1 list-disc pl-5">
              {errors.map((error) => (
                <li key={error}>{error}</li>
              ))}
            </ul>
            <p className="mt-1">Nothing was prepared and no board was created.</p>
          </AlertDescription>
        </Alert>
      ) : null}

      {failure ? (
        <Alert variant="error">
          <AlertDescription>{failure}</AlertDescription>
        </Alert>
      ) : null}

      {command.error ? (
        <Alert variant="error">
          <AlertDescription>{command.error}</AlertDescription>
        </Alert>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button variant="outline" onClick={() => void runPreview()} disabled={previewing}>
          {previewing ? 'Preparing preview…' : 'Preview'}
        </Button>
        {canCreate ? (
          <Button onClick={() => void instantiate()} disabled={command.busy}>
            {command.busy ? 'Creating the board…' : 'Create the board'}
          </Button>
        ) : null}
      </div>

      {preview ? (
        <section aria-label="Template preview" className="space-y-4 border-t pt-4">
          <p className="text-muted-foreground text-xs">
            Prepared {preview.total_payload_bytes} bytes, {preview.total_retained_points} retained
            points and {preview.total_discovered_series} discovered series across the whole
            template, under renderer {preview.renderer_profile} / {preview.renderer_build}. Nothing
            is saved yet.
          </p>
          {preview.items.map((item) => (
            <PreviewItem
              key={item.item_key}
              item={item}
              template={template}
              capture={{ profile: preview.renderer_profile, build: preview.renderer_build }}
            />
          ))}
        </section>
      ) : null}
    </div>
  );
}

function TemplateCard({ template }: { template: TemplateRead }) {
  const [open, setOpen] = useState(false);
  const binderId = useId();
  return (
    <article aria-label={`Template: ${template.title}`} className="space-y-3 rounded-md border p-4">
      <header className="space-y-1">
        <h2 className="font-medium">{template.title}</h2>
        <p className="text-muted-foreground text-sm">{template.description}</p>
        <div className="flex flex-wrap gap-1">
          <Badge variant="outline">{MODE_LABELS[template.mode]}</Badge>
        </div>
      </header>

      <div className="grid gap-4 sm:grid-cols-2">
        <section aria-label={`Slots of ${template.title}`}>
          <h3 className="text-muted-foreground mb-1 text-xs">Binding slots</h3>
          <ul className="space-y-1 text-sm">
            {template.slots.map((slot) => (
              <li key={slot.name}>
                {SLOT_LABELS[slot.slot_type]}
                <span className="text-muted-foreground text-xs"> — {slotHint(slot)}</span>
              </li>
            ))}
          </ul>
        </section>
        <section aria-label={`Items of ${template.title}`}>
          <h3 className="text-muted-foreground mb-1 text-xs">Items it generates</h3>
          <ol className="space-y-1 text-sm">
            {template.items.map((item) => (
              <li key={item.item_key}>
                {item.position}. {item.title}
                <span className="text-muted-foreground text-xs"> — {KIND_LABELS[item.kind]}</span>
                {item.cites.length > 0 ? (
                  <span className="text-muted-foreground text-xs">
                    , cites {citedTitles(template, item.cites)}
                  </span>
                ) : null}
              </li>
            ))}
          </ol>
        </section>
      </div>

      <Button
        variant="outline"
        size="sm"
        aria-expanded={open}
        aria-controls={binderId}
        onClick={() => setOpen(!open)}
      >
        Bind this template
      </Button>

      {open ? (
        <div id={binderId}>
          <TemplateBinder template={template} />
        </div>
      ) : null}
    </article>
  );
}

export default function TemplatesView() {
  const query = useTemplates();

  return (
    <PageContainer>
      <div className="space-y-5">
        <PageHeader title="Starter templates" />

        {query.error ? (
          <Alert variant="error" className="flex items-center gap-3">
            <AlertDescription className="flex-1">
              Could not load the starter templates:{' '}
              {getApiErrorMessage(query.error)}
            </AlertDescription>
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Retry
            </Button>
          </Alert>
        ) : null}

        {query.isPending ? <Skeleton className="h-64 w-full" /> : null}

        {query.data ? (
          <div className="space-y-4">
            {query.data.templates.map((template) => (
              <TemplateCard key={template.key} template={template} />
            ))}
            {query.data.templates.length === 0 ? (
              <p className="text-muted-foreground text-sm">This build ships no starter template.</p>
            ) : null}
          </div>
        ) : null}
      </div>
    </PageContainer>
  );
}
