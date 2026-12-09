import { LoadError } from '@/components/load-error';
import { MetricPicker } from '@/components/metric-picker';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { useSelectedMetrics } from '@/hooks/use-metric-search';
import { SourceKindSchema, TiterBasisSchema } from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import type { ResponseDraft } from '../lib/response-drafts';
import {
  type MetricChoice,
  SOURCE_LABELS,
  type SpecDraft,
  TITER_BASIS_LABELS,
} from '../lib/response-spec-drafts';
import { defaultEventTolerance, type EventToleranceDefaults } from '../lib/response-window-drafts';

export function ResponseMetricFields({
  id,
  draft,
  metric,
  selectedMetric,
  massUnitId,
  toleranceDefaults,
  quantity,
  fixedBasis,
  disabled,
  onChange,
}: {
  id: string;
  draft: SpecDraft;
  metric: MetricChoice | undefined;
  selectedMetric: ReturnType<typeof useSelectedMetrics>;
  massUnitId: string | undefined;
  toleranceDefaults?: EventToleranceDefaults;
  quantity?: ResponseDraft['quantity'];
  fixedBasis: boolean;
  disabled: boolean;
  onChange: (next: SpecDraft) => void;
}) {
  const chosenMetric = selectedMetric.data.find((row) => row.id === draft.metricId);
  const isRate = draft.method === 'rate:v1';
  const set = <K extends keyof SpecDraft>(field: K, value: SpecDraft[K]) =>
    onChange({ ...draft, [field]: value });
  const updateTolerance = (source: SpecDraft['sourceKind'], code?: string) =>
    draft.toleranceRule &&
    toleranceDefaults &&
    defaultEventTolerance(toleranceDefaults, source, code);
  const metricLabel = !draft.metricId
    ? undefined
    : chosenMetric
      ? `${chosenMetric.display_name} (${chosenMetric.code})${chosenMetric.is_active ? '' : ' · Inactive'}`
      : `${selectedMetric.loading ? 'Loading selected metric' : 'Selected metric unavailable'} · ${draft.metricId}`;
  return (
    <>
      <div>
        <Label htmlFor={`${id}-source`}>Source</Label>
        <select
          id={`${id}-source`}
          className={designSelectClass}
          value={draft.sourceKind}
          disabled={disabled}
          onChange={(event) => {
            const sourceKind = SourceKindSchema.parse(event.target.value);
            onChange({
              ...draft,
              sourceKind,
              assayMethod: sourceKind === 'assay_results' ? draft.assayMethod : '',
              ...updateTolerance(sourceKind, metric?.code),
            });
          }}
        >
          {SourceKindSchema.options.map((source) => (
            <option key={source} value={source}>
              {SOURCE_LABELS[source]}
            </option>
          ))}
        </select>
      </div>
      <div className="space-y-2">
        <Label htmlFor={`${id}-metric`}>Metric</Label>
        <MetricPicker
          id={`${id}-metric`}
          label={metricLabel}
          placeholder="Choose a metric"
          disabled={disabled}
          filter={quantity ? { response_quantity: quantity } : undefined}
          selectedIds={draft.metricId ? [draft.metricId] : []}
          onSelect={(row) => {
            const basis = TiterBasisSchema.safeParse(row.quantity_kind);
            const titerBasis =
              !fixedBasis &&
              basis.success &&
              (draft.titerBasis || row.species === 'product' || basis.data !== 'concentration')
                ? basis.data
                : draft.titerBasis;
            const sourceKind =
              titerBasis === 'cell_content' ||
              (titerBasis === 'mass_fraction' && !draft.densityKgPerL)
                ? 'assay_results'
                : draft.sourceKind;
            onChange({
              ...draft,
              metricId: row.id,
              titerBasis: isRate ? '' : titerBasis,
              sourceKind,
              ...(isRate ? { inputBasisChoice: '', outputChoice: '' } : {}),
              ...(!isRate && titerBasis
                ? {
                    outputChoice:
                      (titerBasis === 'active_titer' ? row.default_unit_id : massUnitId) ?? '',
                  }
                : {}),
              ...updateTolerance(sourceKind, row.code),
            });
          }}
        />
        {selectedMetric.error && (
          <LoadError error={selectedMetric.error} onRetry={() => void selectedMetric.refetch()} />
        )}
      </div>
      {!isRate && draft.titerBasis && (
        <div>
          <Label htmlFor={`${id}-titer-basis`}>Titer basis</Label>
          <select
            id={`${id}-titer-basis`}
            className={designSelectClass}
            value={draft.titerBasis}
            disabled={disabled || fixedBasis}
            onChange={(event) => {
              const titerBasis = TiterBasisSchema.parse(event.target.value);
              const sourceKind =
                titerBasis === 'cell_content' ||
                (titerBasis === 'mass_fraction' && !draft.densityKgPerL)
                  ? 'assay_results'
                  : draft.sourceKind;
              onChange({
                ...draft,
                titerBasis,
                sourceKind,
                outputChoice:
                  (titerBasis === 'active_titer' ? metric?.default_unit_id : massUnitId) ?? '',
                ...updateTolerance(sourceKind, metric?.code),
              });
            }}
          >
            {TiterBasisSchema.options.map((basis) => (
              <option key={basis} value={basis}>
                {TITER_BASIS_LABELS[basis]}
              </option>
            ))}
          </select>
        </div>
      )}
      {draft.titerBasis === 'mass_fraction' && (
        <div>
          <Label htmlFor={`${id}-density`}>Density override (kg/L)</Label>
          <Input
            id={`${id}-density`}
            inputMode="decimal"
            value={draft.densityKgPerL}
            disabled={disabled}
            placeholder="Use the sample’s broth density"
            onChange={(event) => set('densityKgPerL', event.target.value)}
          />
        </div>
      )}
      {draft.sourceKind === 'assay_results' && (
        <div>
          <Label htmlFor={`${id}-assay-method`}>Assay method (exact, optional)</Label>
          <Input
            id={`${id}-assay-method`}
            value={draft.assayMethod}
            disabled={disabled}
            onChange={(event) => set('assayMethod', event.target.value)}
          />
          <p className="text-muted-foreground mt-1 text-xs">Leave empty to accept any method.</p>
        </div>
      )}
    </>
  );
}
