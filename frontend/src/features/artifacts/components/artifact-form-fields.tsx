import { useEffect, useRef, useState } from 'react';
import { OptionSelect, type SelectOption } from '@/components/option-select';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { KPI_STATISTIC_LABELS } from '@/lib/render/kpi-rendering';
import { QUALITY_META } from '@/lib/status';
import { textareaClass } from '@/lib/textarea-class';
import { KpiStatisticSchema } from '@/lib/validation/artifacts.schema';
import { type Quality, QualitySchema } from '@/lib/validation/common.schema';
import {
  type ArtifactDraft,
  type CitableEvidence,
  type CitedEvidence,
  citeEvidence,
  draftBlockId,
  type EffectsDraft,
  type KpiDraft,
  type MarkdownDraft,
  type NarrativeDraftBlock,
  type ResponseTableDraft,
  type TableDraftFields,
  type TimeseriesDraft,
} from '../lib/artifact-drafts';
import {
  AcquisitionChecklist,
  ExperimentSelect,
  MetricChecklist,
  ResponseChecklist,
  ResponseSelect,
  RunChecklist,
  useCitableArtifacts,
  useExperimentResponses,
} from './artifact-pickers';

const ALIGNMENT_OPTIONS: SelectOption<TimeseriesDraft['alignment']>[] = [
  { value: 'relative', label: 'Elapsed hours' },
  { value: 'absolute', label: 'Clock time' },
];

const DIRECTION_OPTIONS: SelectOption<TableDraftFields['direction']>[] = [
  { value: 'asc', label: 'Ascending' },
  { value: 'desc', label: 'Descending' },
];

const STATISTIC_OPTIONS: SelectOption<KpiDraft['statistic']>[] = KpiStatisticSchema.options.map(
  (statistic) => ({ value: statistic, label: KPI_STATISTIC_LABELS[statistic] })
);

const SAMPLE_ROLE_OPTIONS: SelectOption<KpiDraft['sampleRole']>[] = [
  { value: '', label: 'Every role' },
  { value: 'treatment', label: 'Treatment' },
  { value: 'control', label: 'Control' },
];

const KPI_GROUP_OPTIONS: SelectOption<'cohort' | 'treatment'>[] = [
  { value: 'cohort', label: 'Whole cohort' },
  { value: 'treatment', label: 'Per treatment' },
];

const LEVEL_OPTIONS: SelectOption<string>[] = ['1', '2', '3', '4'].map((level) => ({
  value: level,
  label: level,
}));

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
      <RunChecklist legend="Runs" value={draft.runIds} onChange={(runIds) => set({ runIds })} />
      <MetricChecklist value={draft.metricIds} onChange={(metricIds) => set({ metricIds })} />
      <AcquisitionChecklist
        runIds={draft.runIds}
        value={draft.acquisitionIds}
        onChange={(acquisitionIds) => set({ acquisitionIds })}
      />
      <Field label="Alignment">
        <OptionSelect
          value={draft.alignment}
          onChange={(alignment) => set({ alignment })}
          options={ALIGNMENT_OPTIONS}
        />
      </Field>
      <Field label="Event anchor">
        <Input
          value={
            draft.eventAnchorKind
              ? [draft.eventOccurrence, draft.eventAnchorKind].filter(Boolean).join(' ')
              : draft.eventAnchor
          }
          readOnly={Boolean(draft.eventAnchorKind)}
          onChange={(event) => set({ eventAnchor: event.target.value })}
        />
      </Field>
      <Field label="Phase filter">
        <Input
          value={draft.phaseFilter}
          onChange={(event) => set({ phaseFilter: event.target.value })}
        />
      </Field>
      <Field label="Point budget">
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
              {QUALITY_META[quality].label}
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
  const responses = useExperimentResponses(draft.experimentId);
  return (
    <>
      <div className="sm:col-span-2">
        <Field label="Experiment">
          <ExperimentSelect
            value={draft.experimentId}
            onChange={(experimentId) =>
              onChange({ experimentId, responseIds: '', sortResponseId: '' })
            }
          />
        </Field>
      </div>
      <ResponseChecklist
        responses={responses}
        hint="Leave empty to keep every active response."
        value={draft.responseIds}
        onChange={(responseIds) => onChange({ responseIds })}
      />
      <RunChecklist
        legend="Runs"
        hint="Leave empty to keep the experiment's own cohort."
        value={draft.runIds}
        onChange={(runIds) => onChange({ runIds })}
      />
      <RunChecklist
        legend="Reference runs"
        value={draft.referenceRunIds}
        onChange={(referenceRunIds) => onChange({ referenceRunIds })}
      />
      <Field label="Sort by response">
        <ResponseSelect
          responses={responses}
          emptyLabel="Default order"
          value={draft.sortResponseId}
          onChange={(sortResponseId) => onChange({ sortResponseId })}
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
        <OptionSelect
          value={draft.direction}
          onChange={(direction) => onChange({ direction })}
          options={DIRECTION_OPTIONS}
        />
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

export function EffectsFields({
  draft,
  onChange,
}: {
  draft: EffectsDraft;
  onChange: (draft: EffectsDraft) => void;
}) {
  const responses = useExperimentResponses(draft.experimentId);
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Field label="Experiment">
        <ExperimentSelect
          value={draft.experimentId}
          onChange={(experimentId) => onChange({ ...draft, experimentId, responseId: '' })}
        />
      </Field>
      <Field label="Response">
        <ResponseSelect
          responses={responses}
          emptyLabel="Select response"
          value={draft.responseId}
          onChange={(responseId) => onChange({ ...draft, responseId })}
        />
      </Field>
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
  const responses = useExperimentResponses(draft.experimentId);
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <TableFields
        draft={draft}
        onChange={(patch) => set('experimentId' in patch ? { ...patch, responseId: '' } : patch)}
      />
      <Field label="Response">
        <ResponseSelect
          responses={responses}
          emptyLabel="Select response"
          value={draft.responseId}
          onChange={(responseId) => set({ responseId })}
        />
      </Field>
      <Field label="Statistic">
        <OptionSelect
          value={draft.statistic}
          onChange={(statistic) => set({ statistic })}
          options={STATISTIC_OPTIONS}
        />
      </Field>
      <Field label="Group by">
        <OptionSelect
          value={draft.byTreatment ? 'treatment' : 'cohort'}
          onChange={(group) => set({ byTreatment: group === 'treatment' })}
          options={KPI_GROUP_OPTIONS}
        />
      </Field>
      <Field label="Block label">
        <Input
          value={draft.blockLabel}
          onChange={(event) => set({ blockLabel: event.target.value })}
        />
      </Field>
      <Field label="Sample role">
        <OptionSelect
          value={draft.sampleRole}
          onChange={(sampleRole) => set({ sampleRole })}
          options={SAMPLE_ROLE_OPTIONS}
        />
      </Field>
    </div>
  );
}

const INLINE_HINT =
  'Inline markup: *emphasis*, **strong**, `code`, and [label](cite:1) for citation 1.';

/** Name the evidence a citation pins, then place it where the cursor left off. */
function CiteEvidence({
  evidence,
  onCite,
}: {
  evidence: readonly CitableEvidence[];
  onCite: (evidence: CitableEvidence, label: string) => void;
}) {
  const [materializationId, setMaterializationId] = useState('');
  const [label, setLabel] = useState('');
  const chosen = evidence.find((entry) => entry.materializationId === materializationId);
  const insert = () => {
    if (!chosen) return;
    onCite(chosen, label.trim());
    setMaterializationId('');
    setLabel('');
  };

  return (
    <>
      <Field label="Cited artifacts">
        <OptionSelect
          value={materializationId}
          onChange={setMaterializationId}
          options={[
            { value: '', label: 'No citation' },
            ...evidence.map((entry) => ({ value: entry.materializationId, label: entry.title })),
          ]}
        />
      </Field>
      <Field
        label="Citation label"
        hint="Where two board items show one artifact, use that item's key."
      >
        <Input value={label} onChange={(event) => setLabel(event.target.value)} />
      </Field>
      <div className="sm:col-span-2">
        <Button type="button" size="sm" variant="outline" disabled={!chosen} onClick={insert}>
          Add citation
        </Button>
      </div>
    </>
  );
}

function Citations({
  citations,
  known,
}: {
  citations: readonly CitedEvidence[];
  known: readonly CitableEvidence[];
}) {
  const titles = new Map(known.map((entry) => [entry.materializationId, entry.title]));
  return (
    <section aria-label="Citations">
      <h3 className="mb-1 text-sm font-medium">Citations</h3>
      <ol className="space-y-1 text-sm">
        {citations.map((citation, index) => (
          <li key={citation.materializationId}>
            [{index + 1}]{' '}
            {citation.title ?? titles.get(citation.materializationId) ?? 'Saved citation'}
          </li>
        ))}
      </ol>
    </section>
  );
}

function BlockFields({
  block,
  evidence,
  onChange,
  onCite,
}: {
  block: NarrativeDraftBlock;
  evidence: readonly CitableEvidence[];
  onChange: (block: NarrativeDraftBlock) => void;
  onCite: (evidence: CitableEvidence, label: string) => void;
}) {
  if (block.type === 'heading') {
    return (
      <div className="grid gap-3 sm:grid-cols-[8rem_1fr]">
        <Field label="Level">
          <OptionSelect
            value={String(block.level)}
            onChange={(level) => onChange({ ...block, level: Number(level) })}
            options={LEVEL_OPTIONS}
          />
        </Field>
        <Field label="Heading" hint={INLINE_HINT}>
          <Input
            value={block.text}
            onChange={(event) => onChange({ ...block, text: event.target.value })}
          />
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
            className={textareaClass}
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
            className={textareaClass}
            value={block.text}
            onChange={(event) => onChange({ ...block, text: event.target.value })}
          />
        </Field>
      </div>
      <CiteEvidence evidence={evidence} onCite={onCite} />
    </div>
  );
}

export function MarkdownFields({
  draft,
  onChange,
}: {
  draft: MarkdownDraft;
  onChange: (draft: ArtifactDraft) => void;
}) {
  const setBlocks = (blocks: NarrativeDraftBlock[]) => onChange({ ...draft, blocks });
  const citable = useCitableArtifacts(true);
  const cite = (index: number, chosen: CitableEvidence, label: string) => {
    const { citations, markup } = citeEvidence(draft.citations, chosen, label);
    onChange({
      ...draft,
      citations,
      blocks: draft.blocks.map((block, position) =>
        position === index && block.type === 'paragraph'
          ? { ...block, text: `${block.text}${markup}` }
          : block
      ),
    });
  };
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
    moved.current = {
      id: next[index].id,
      direction: delta < 0 ? 'up' : 'down',
    };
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
            evidence={citable}
            onChange={(next) =>
              setBlocks(draft.blocks.map((entry, position) => (position === index ? next : entry)))
            }
            onCite={(chosen, label) => cite(index, chosen, label)}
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
      {draft.citations.length > 0 ? (
        <Citations citations={draft.citations} known={citable} />
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            setBlocks([
              ...draft.blocks,
              { id: draftBlockId(), type: 'heading', level: 2, text: '' },
            ])
          }
        >
          Add heading
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            setBlocks([...draft.blocks, { id: draftBlockId(), type: 'paragraph', text: '' }])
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
