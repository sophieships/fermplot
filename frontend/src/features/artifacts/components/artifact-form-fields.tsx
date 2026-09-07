'use client';

import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { designSelectClass, designTextareaClass } from '@/features/experiments/lib/design-utils';
import { QualitySchema, type Quality } from '@/lib/validation/common.schema';
import { KpiStatisticSchema } from '@/lib/validation/artifacts.schema';
import { KPI_STATISTIC_LABELS } from '@/lib/render/kpi-rendering';
import {
  type ArtifactDraft,
  citationMarkup,
  draftBlockId,
  type KpiDraft,
  type MarkdownDraft,
  type NarrativeDraftBlock,
  type ResponseTableDraft,
  type TableDraftFields,
  type TimeseriesDraft,
} from '../lib/artifact-drafts';

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      {/* The hint sits outside the label: inside it, it would join the field's accessible name. */}
      <label className="block text-sm">
        <span className="mb-1 block font-medium">{label}</span>
        {children}
      </label>
      {hint ? <p className="text-muted-foreground mt-1 text-xs">{hint}</p> : null}
    </div>
  );
}

export function TimeseriesFields({
  draft,
  onChange,
}: {
  draft: TimeseriesDraft;
  onChange: (draft: ArtifactDraft) => void;
}) {
  const set = (patch: Partial<TimeseriesDraft>) => onChange({ ...draft, ...patch });
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="sm:col-span-2">
        <Field label="Run IDs" hint="One selection, in the order the chart draws it.">
          <textarea
            className={designTextareaClass}
            value={draft.runIds}
            onChange={(event) => set({ runIds: event.target.value })}
          />
        </Field>
      </div>
      <Field label="Metric IDs" hint="Leave empty to keep every discovered metric.">
        <textarea
          className={designTextareaClass}
          value={draft.metricIds}
          onChange={(event) => set({ metricIds: event.target.value })}
        />
      </Field>
      <Field label="Acquisition IDs" hint="Leave empty to keep the selection's own acquisitions.">
        <textarea
          className={designTextareaClass}
          value={draft.acquisitionIds}
          onChange={(event) => set({ acquisitionIds: event.target.value })}
        />
      </Field>
      <Field label="Alignment">
        <select
          className={designSelectClass}
          value={draft.alignment}
          onChange={(event) => set({ alignment: event.target.value as 'relative' | 'absolute' })}
        >
          <option value="relative">Elapsed hours</option>
          <option value="absolute">Wall-clock time</option>
        </select>
      </Field>
      <Field label="Event anchor" hint="Re-zeroes each run at its own event.">
        <Input
          value={draft.eventAnchor}
          onChange={(event) => set({ eventAnchor: event.target.value })}
        />
      </Field>
      <Field label="Phase filter">
        <Input
          value={draft.phaseFilter}
          onChange={(event) => set({ phaseFilter: event.target.value })}
        />
      </Field>
      <Field label="Point budget" hint="Display reduction only; it cannot change a scientific value.">
        <Input
          inputMode="numeric"
          value={draft.pointBudget}
          onChange={(event) => set({ pointBudget: event.target.value })}
        />
      </Field>
      <Field label="Start hours">
        <Input
          inputMode="decimal"
          value={draft.startHours}
          onChange={(event) => set({ startHours: event.target.value })}
        />
      </Field>
      <Field label="End hours">
        <Input
          inputMode="decimal"
          value={draft.endHours}
          onChange={(event) => set({ endHours: event.target.value })}
        />
      </Field>
      <fieldset className="sm:col-span-2">
        <legend className="mb-1 text-sm font-medium">Quality</legend>
        <div className="flex flex-wrap gap-3">
          {QualitySchema.options.map((quality: Quality) => (
            <label key={quality} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={draft.quality.includes(quality)}
                onChange={(event) =>
                  set({
                    quality: event.target.checked
                      ? [...draft.quality, quality]
                      : draft.quality.filter((entry) => entry !== quality),
                  })
                }
              />
              {quality}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={draft.includeEvents}
          onChange={(event) => set({ includeEvents: event.target.checked })}
        />
        Include run events
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={draft.includePhases}
          onChange={(event) => set({ includePhases: event.target.checked })}
        />
        Include process phases
      </label>
    </div>
  );
}

function TableFields({
  draft,
  onChange,
}: {
  draft: TableDraftFields;
  onChange: (patch: Partial<TableDraftFields>) => void;
}) {
  return (
    <>
      <div className="sm:col-span-2">
        <Field label="Experiment ID">
          <Input
            value={draft.experimentId}
            onChange={(event) => onChange({ experimentId: event.target.value })}
          />
        </Field>
      </div>
      <Field label="Response IDs" hint="Leave empty to keep every active response.">
        <textarea
          className={designTextareaClass}
          value={draft.responseIds}
          onChange={(event) => onChange({ responseIds: event.target.value })}
        />
      </Field>
      <Field label="Run IDs" hint="Leave empty to keep the study's own cohort.">
        <textarea
          className={designTextareaClass}
          value={draft.runIds}
          onChange={(event) => onChange({ runIds: event.target.value })}
        />
      </Field>
      <Field label="Reference run IDs">
        <textarea
          className={designTextareaClass}
          value={draft.referenceRunIds}
          onChange={(event) => onChange({ referenceRunIds: event.target.value })}
        />
      </Field>
      <Field label="Sort response ID">
        <Input
          value={draft.sortResponseId}
          onChange={(event) => onChange({ sortResponseId: event.target.value })}
        />
      </Field>
      <Field label="Page size">
        <Input
          inputMode="numeric"
          value={draft.limit}
          onChange={(event) => onChange({ limit: event.target.value })}
        />
      </Field>
      <Field label="Offset">
        <Input
          inputMode="numeric"
          value={draft.offset}
          onChange={(event) => onChange({ offset: event.target.value })}
        />
      </Field>
      <Field label="Direction">
        <select
          className={designSelectClass}
          value={draft.direction}
          onChange={(event) => onChange({ direction: event.target.value as 'asc' | 'desc' })}
        >
          <option value="asc">Ascending</option>
          <option value="desc">Descending</option>
        </select>
      </Field>
    </>
  );
}

export function ResponseTableFields({
  draft,
  onChange,
}: {
  draft: ResponseTableDraft;
  onChange: (draft: ArtifactDraft) => void;
}) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <TableFields draft={draft} onChange={(patch) => onChange({ ...draft, ...patch })} />
    </div>
  );
}

export function KpiFields({
  draft,
  onChange,
}: {
  draft: KpiDraft;
  onChange: (draft: ArtifactDraft) => void;
}) {
  const set = (patch: Partial<KpiDraft>) => onChange({ ...draft, ...patch });
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <TableFields draft={draft} onChange={set} />
      <Field label="Response ID">
        <Input value={draft.responseId} onChange={(event) => set({ responseId: event.target.value })} />
      </Field>
      <Field
        label="Statistic"
        hint="One number the prepared study summary already publishes; there is no formula."
      >
        <select
          className={designSelectClass}
          value={draft.statistic}
          onChange={(event) =>
            set({ statistic: event.target.value as KpiDraft['statistic'] })
          }
        >
          {KpiStatisticSchema.options.map((statistic) => (
            <option key={statistic} value={statistic}>
              {KPI_STATISTIC_LABELS[statistic]}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Block label">
        <Input value={draft.blockLabel} onChange={(event) => set({ blockLabel: event.target.value })} />
      </Field>
      <Field label="Sample role">
        <select
          className={designSelectClass}
          value={draft.sampleRole}
          onChange={(event) => set({ sampleRole: event.target.value as KpiDraft['sampleRole'] })}
        >
          <option value="">Every role</option>
          <option value="treatment">Treatment</option>
          <option value="control">Control</option>
        </select>
      </Field>
    </div>
  );
}

/** Evidence a citation may name by title instead of by raw materialization id. */
export interface CitableEvidence {
  materializationId: string;
  title: string;
}

const INLINE_HINT =
  'Inline markup: *emphasis*, **strong**, `code`, and [label](cite:materialization-id).';

/** Name the evidence a citation pins, then place it where the cursor left off. */
function CiteEvidence({
  evidence,
  onInsert,
}: {
  evidence: readonly CitableEvidence[] | null;
  onInsert: (markup: string) => void;
}) {
  const [materializationId, setMaterializationId] = useState('');
  const [label, setLabel] = useState('');
  const insert = () => {
    onInsert(citationMarkup(materializationId, label.trim()));
    setMaterializationId('');
    setLabel('');
  };

  return (
    <>
      <Field
        label="Cited evidence"
        hint="Uncited text stays the author's own; it is never labelled a calculated fact."
      >
        {evidence === null ? (
          <Input
            value={materializationId}
            onChange={(event) => setMaterializationId(event.target.value)}
          />
        ) : (
          <select
            className={designSelectClass}
            value={materializationId}
            onChange={(event) => setMaterializationId(event.target.value)}
          >
            <option value="">No citation</option>
            {evidence.map((entry) => (
              <option key={entry.materializationId} value={entry.materializationId}>
                {entry.title}
              </option>
            ))}
          </select>
        )}
      </Field>
      <Field
        label="Citation label"
        hint="Where two board items show one artifact, the label is what names the item, so use that item's key."
      >
        <Input value={label} onChange={(event) => setLabel(event.target.value)} />
      </Field>
      <div className="sm:col-span-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={materializationId.trim() === ''}
          onClick={insert}
        >
          Add citation
        </Button>
      </div>
    </>
  );
}

function BlockFields({
  block,
  evidence,
  onChange,
}: {
  block: NarrativeDraftBlock;
  evidence: readonly CitableEvidence[] | null;
  onChange: (block: NarrativeDraftBlock) => void;
}) {
  if (block.type === 'heading') {
    return (
      <div className="grid gap-3 sm:grid-cols-[8rem_1fr]">
        <Field label="Level">
          <select
            className={designSelectClass}
            value={block.level}
            onChange={(event) => onChange({ ...block, level: Number(event.target.value) })}
          >
            {[1, 2, 3, 4].map((level) => (
              <option key={level} value={level}>
                {level}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Heading" hint={INLINE_HINT}>
          <Input value={block.text} onChange={(event) => onChange({ ...block, text: event.target.value })} />
        </Field>
      </div>
    );
  }
  if (block.type === 'list') {
    return (
      <div className="grid gap-3">
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={block.ordered}
            onChange={(event) => onChange({ ...block, ordered: event.target.checked })}
          />
          Numbered
        </label>
        <Field label="Items" hint={`One item per line. ${INLINE_HINT}`}>
          <textarea
            className={designTextareaClass}
            value={block.items}
            onChange={(event) => onChange({ ...block, items: event.target.value })}
          />
        </Field>
      </div>
    );
  }
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="sm:col-span-2">
        <Field label="Paragraph" hint={INLINE_HINT}>
          <textarea
            className={designTextareaClass}
            value={block.text}
            onChange={(event) => onChange({ ...block, text: event.target.value })}
          />
        </Field>
      </div>
      <CiteEvidence
        evidence={evidence}
        onInsert={(markup) => onChange({ ...block, text: `${block.text}${markup}` })}
      />
    </div>
  );
}

export function MarkdownFields({
  draft,
  evidence = null,
  onChange,
}: {
  draft: MarkdownDraft;
  evidence?: readonly CitableEvidence[] | null;
  onChange: (draft: ArtifactDraft) => void;
}) {
  const setBlocks = (blocks: NarrativeDraftBlock[]) => onChange({ ...draft, blocks });
  const controls = useRef(new Map<string, HTMLButtonElement | null>());
  const moved = useRef<{ id: string; direction: 'up' | 'down' } | null>(null);

  // A moved block keeps its controls, but the one that was pressed can become disabled at
  // the end of the list, and a disabled button drops the keyboard back to the document.
  useEffect(() => {
    const target = moved.current;
    if (target === null) return;
    moved.current = null;
    const pressed = controls.current.get(`${target.id}:${target.direction}`);
    const sibling = controls.current.get(
      `${target.id}:${target.direction === 'up' ? 'down' : 'up'}`
    );
    (pressed && !pressed.disabled ? pressed : sibling)?.focus();
  }, [draft.blocks]);

  const move = (index: number, delta: number) => {
    const next = [...draft.blocks];
    const target = index + delta;
    if (target < 0 || target >= next.length) return;
    moved.current = { id: next[index].id, direction: delta < 0 ? 'up' : 'down' };
    [next[index], next[target]] = [next[target], next[index]];
    setBlocks(next);
  };
  return (
    <div className="space-y-4">
      {draft.blocks.map((block, index) => (
        <fieldset key={block.id} className="rounded-md border p-3">
          <legend className="px-1 text-xs font-medium">
            {block.type} {index + 1}
          </legend>
          <BlockFields
            block={block}
            evidence={evidence}
            onChange={(next) =>
              setBlocks(draft.blocks.map((entry, position) => (position === index ? next : entry)))
            }
          />
          <div className="mt-3 flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              ref={(node) => {
                controls.current.set(`${block.id}:up`, node);
              }}
              disabled={index === 0}
              onClick={() => move(index, -1)}
            >
              Move up
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              ref={(node) => {
                controls.current.set(`${block.id}:down`, node);
              }}
              disabled={index === draft.blocks.length - 1}
              onClick={() => move(index, 1)}
            >
              Move down
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={draft.blocks.length === 1}
              onClick={() => setBlocks(draft.blocks.filter((_, position) => position !== index))}
            >
              Remove
            </Button>
          </div>
        </fieldset>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            setBlocks([...draft.blocks, { id: draftBlockId(), type: 'heading', level: 2, text: '' }])
          }
        >
          Add heading
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            setBlocks([
              ...draft.blocks,
              { id: draftBlockId(), type: 'paragraph', text: '' },
            ])
          }
        >
          Add paragraph
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            setBlocks([
              ...draft.blocks,
              { id: draftBlockId(), type: 'list', ordered: false, items: '' },
            ])
          }
        >
          Add list
        </Button>
      </div>
    </div>
  );
}
