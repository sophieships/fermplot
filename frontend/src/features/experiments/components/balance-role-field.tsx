import { MetricPicker } from '@/components/metric-picker';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { BalanceRoleOption, EntryRoleOption } from '@/lib/api/endpoints/balance-methods';
import type { components } from '@/lib/api/generated/openapi';
import { BALANCE_ROLE_LABELS, ENTRY_ROLE_LABELS } from '@/lib/balance-role-labels';
import { cn } from '@/lib/utils';
import { SourceKindSchema } from '@/lib/validation/experiment-responses.schema';
import { designSelectClass } from '../lib/design-utils';
import {
  type ResponseInputDraft,
  responseInputDraft,
  SOURCE_LABELS,
} from '../lib/response-spec-drafts';
import { ResponseBindingsEditor } from './response-bindings-editor';

type SelectedMetric = components['schemas']['SelectedMetric'];

export function BalanceRoleField({
  experimentId,
  id,
  option,
  input,
  metric,
  species,
  disabled,
  filterPending,
  previewOutcome,
  errors,
  onChange,
}: {
  experimentId: string;
  id: string;
  option:
    | BalanceRoleOption
    | EntryRoleOption
    | { label: string; quantity_kind: BalanceRoleOption['quantity_kind'] };
  input?: ResponseInputDraft;
  metric?: SelectedMetric;
  species?: string;
  disabled: boolean;
  filterPending: boolean;
  previewOutcome?: string;
  errors: readonly string[];
  onChange: (input: ResponseInputDraft | undefined) => void;
}) {
  const topLevel = 'required' in option;
  const delivered = topLevel && option.quantity_kind === 'cumulative_amount_delivered';
  const label =
    'label' in option
      ? option.label
      : topLevel
        ? BALANCE_ROLE_LABELS[option.role]
        : ENTRY_ROLE_LABELS[option.role];
  return (
    <fieldset
      className={cn(
        'min-w-0 space-y-3 rounded-md border px-3 pb-3',
        !topLevel && input && 'sm:col-span-2'
      )}
      disabled={disabled}
      aria-describedby={delivered ? `${id}-feed-note` : undefined}
    >
      <legend className="px-1 text-sm font-medium">{label}</legend>
      {delivered && (
        <p id={`${id}-feed-note`} className="text-muted-foreground text-xs">
          Leave empty when the run&apos;s solutions record this feed.
        </p>
      )}
      <div className={cn('grid gap-3', (topLevel || input) && 'sm:grid-cols-2 lg:grid-cols-3')}>
        <div>
          <Label htmlFor={`${id}-metric`}>Metric</Label>
          <MetricPicker
            id={`${id}-metric`}
            label={
              metric
                ? `${metric.display_name} (${metric.code})${metric.is_active ? '' : ' · Inactive'}`
                : input?.metricId
            }
            placeholder="Choose a metric"
            disabled={disabled || filterPending}
            selectedIds={input ? [input.metricId] : []}
            filter={{ quantity_kind: option.quantity_kind, species }}
            onSelect={(row) =>
              onChange({
                ...responseInputDraft(),
                metricId: row.id,
                sourceKind:
                  row.measurement_category === 'offline_assay' ? 'assay_results' : 'measurements',
              })
            }
          />
        </div>
        {input && (
          <>
            <div>
              <Label htmlFor={`${id}-source`}>Source</Label>
              <select
                id={`${id}-source`}
                className={designSelectClass}
                value={input.sourceKind}
                onChange={(event) => {
                  const sourceKind = SourceKindSchema.parse(event.target.value);
                  onChange({ ...input, sourceKind, assayMethod: '', acquisitionBindings: [] });
                }}
              >
                {SourceKindSchema.options.map((source) => (
                  <option key={source} value={source}>
                    {SOURCE_LABELS[source]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <Label htmlFor={`${id}-acquisition`}>Acquisition per run</Label>
              <select
                id={`${id}-acquisition`}
                className={designSelectClass}
                value={input.acquisitionPolicy}
                onChange={(event) =>
                  onChange({
                    ...input,
                    acquisitionPolicy: event.target.value === 'explicit' ? 'explicit' : 'unique',
                  })
                }
              >
                <option value="unique">The single eligible acquisition</option>
                <option value="explicit">Bound explicitly per run</option>
              </select>
            </div>
            {input.sourceKind === 'assay_results' && (
              <div>
                <Label htmlFor={`${id}-assay-method`}>Assay method (exact, optional)</Label>
                <Input
                  id={`${id}-assay-method`}
                  value={input.assayMethod}
                  onChange={(event) => onChange({ ...input, assayMethod: event.target.value })}
                />
              </div>
            )}
          </>
        )}
      </div>
      {input?.acquisitionPolicy === 'explicit' && (
        <ResponseBindingsEditor
          experimentId={experimentId}
          kind="acquisition"
          sourceKind={input.sourceKind}
          bindings={input.acquisitionBindings}
          disabled={disabled}
          onChange={(bindings) => onChange({ ...input, acquisitionBindings: bindings })}
        />
      )}
      {input && (
        <Button
          type="button"
          disabled={disabled}
          variant="outline"
          size="sm"
          onClick={() => onChange(undefined)}
        >
          Clear metric
        </Button>
      )}
      {errors.map((error) => (
        <p key={error} role="alert" className="text-destructive text-sm">
          {error}
        </p>
      ))}
      {previewOutcome && (
        <p role="status" className="text-sm">
          {previewOutcome}
        </p>
      )}
    </fieldset>
  );
}
