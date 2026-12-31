import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { useUnitList } from '@/hooks/use-unit-symbols';
import type {
  MeasurementCategory,
  Metric,
  QuantityKind,
  SubMetric,
} from '@/lib/api/endpoints/metrics';
import { useMetricMutations } from '../hooks/use-metric-mutations';
import { isMeasurementCategory } from '../lib/category-helpers';
import { isQuantityKind, QUANTITY_KIND_LABELS, takesSpecies } from '../lib/quantity-kinds';
import { AlternativeNamesEditor } from './alternative-names-editor';
import { SubMetricsEditor } from './sub-metrics-editor';

interface MetricFormProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editingMetric?: Metric;
  onSuccess: (code: string) => void;
}

const CATEGORY_OPTIONS = [
  { value: 'process_variable', label: 'Process variable' },
  { value: 'offline_assay', label: 'Offline assay' },
  { value: 'calculated', label: 'Calculated' },
  { value: 'derived', label: 'Derived' },
];

const UNCLASSIFIED = 'unclassified';
const QUANTITY_KIND_OPTIONS = Object.entries(QUANTITY_KIND_LABELS) as [QuantityKind, string][];
type AnalysisRole = NonNullable<Metric['analysis_role']>;
const ANALYSIS_ROLE_LABELS = {
  biomass: 'Biomass',
  product: 'Product',
  substrate: 'Substrate',
  peak: 'Peak',
} satisfies Record<AnalysisRole, string>;
const SPECIES_CODE = /^[a-z][a-z0-9_]{0,49}$/;

function parseFiniteNumber(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function getInitialFormState(metric?: Metric) {
  if (metric) {
    return {
      defaultUnit: metric.default_unit_id ?? '',
      displayName: metric.display_name,
      description: metric.description ?? '',
      category: metric.measurement_category ?? ('' as MeasurementCategory | ''),
      quantityKind: metric.quantity_kind ?? ('' as QuantityKind | ''),
      analysisRole: metric.analysis_role ?? null,
      species: metric.species ?? '',
      isTimeseries: metric.is_timeseries,
      alternativeNames: metric.alternative_names,
      subMetrics: metric.sub_metrics,
      validationMin: metric.validation_min?.toString() ?? '',
      validationMax: metric.validation_max?.toString() ?? '',
    };
  }
  return {
    defaultUnit: '',
    displayName: '',
    description: '',
    category: '' as MeasurementCategory | '',
    quantityKind: '' as QuantityKind | '',
    analysisRole: null,
    species: '',
    isTimeseries: true,
    alternativeNames: [] as string[],
    subMetrics: [] as SubMetric[],
    validationMin: '',
    validationMax: '',
  };
}

export function MetricForm({ open, onOpenChange, editingMetric, onSuccess }: MetricFormProps) {
  const mutations = useMetricMutations(onSuccess);
  const record = editingMetric?.code ?? '';
  const [session, setSession] = useState({ open, record, number: 0 });
  if (session.open !== open || (open && session.record !== record)) {
    setSession({
      open,
      record: open ? record : session.record,
      number: session.number + Number(open && !session.open),
    });
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* aria-describedby={undefined}: the form needs no description, and Radix warns unless
          the absence is declared. */}
      <DialogContent
        className="max-h-[90vh] overflow-y-auto sm:max-w-2xl"
        aria-describedby={undefined}
      >
        <DialogHeader>
          <DialogTitle>{editingMetric ? 'Edit metric' : 'Create metric'}</DialogTitle>
        </DialogHeader>

        <MetricFormFields
          key={`${session.number}:${session.record}`}
          editingMetric={editingMetric}
          onOpenChange={onOpenChange}
          mutations={mutations}
        />
      </DialogContent>
    </Dialog>
  );
}

function MetricFormFields({
  editingMetric,
  onOpenChange,
  mutations: { create, update, isLoading },
}: Pick<MetricFormProps, 'editingMetric' | 'onOpenChange'> & {
  mutations: ReturnType<typeof useMetricMutations>;
}) {
  const units = useUnitList();
  const isEditing = !!editingMetric;
  const [form, setForm] = useState(() => getInitialFormState(editingMetric));
  const {
    displayName,
    description,
    category,
    quantityKind,
    analysisRole,
    species,
    isTimeseries,
    alternativeNames,
    subMetrics,
    validationMin,
    validationMax,
  } = form;
  const [errors, setErrors] = useState<Record<string, string>>({});
  function change<K extends keyof typeof form>(field: K, value: (typeof form)[K]) {
    setForm((current) => ({ ...current, [field]: value }));
  }

  const validate = (): boolean => {
    const newErrors: Record<string, string> = {};

    if (!displayName.trim()) {
      newErrors.displayName = 'Display name is required';
    }
    if (description.length > 500) {
      newErrors.description = 'Description must be 500 characters or less';
    }

    if (takesSpecies(quantityKind) && !SPECIES_CODE.test(species.trim())) {
      newErrors.species = species.trim()
        ? 'Species must be a lower-case code of letters, digits and underscores, such as glucose'
        : 'Species is required for this quantity kind';
    }

    const minVal = parseFiniteNumber(validationMin);
    const maxVal = parseFiniteNumber(validationMax);
    if (validationMin.trim() && minVal === null) {
      newErrors.validationMin = 'Minimum must be a number';
    }
    if (validationMax.trim() && maxVal === null) {
      newErrors.validationMax = 'Maximum must be a number';
    }
    if (minVal !== null && maxVal !== null && maxVal <= minVal) {
      newErrors.validationMax = 'Maximum must be greater than minimum';
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!validate()) return;

    const data = {
      display_name: displayName.trim(),
      ...(form.defaultUnit && form.defaultUnit !== editingMetric?.default_unit_id
        ? { default_unit_id: form.defaultUnit }
        : {}),
      description: description.trim() || null,
      ...(category === '' || isMeasurementCategory(category)
        ? { measurement_category: category || null }
        : {}),
      ...(quantityKind === '' || isQuantityKind(quantityKind)
        ? {
            quantity_kind: quantityKind || null,
            species: takesSpecies(quantityKind) ? species.trim() : null,
          }
        : {}),
      analysis_role: analysisRole,
      is_timeseries: isTimeseries,
      alternative_names: alternativeNames,
      sub_metrics: subMetrics,
      validation_min: parseFiniteNumber(validationMin),
      validation_max: parseFiniteNumber(validationMax),
    };

    if (isEditing) {
      update.mutate({ code: editingMetric.code, data });
    } else {
      create.mutate(data);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="space-y-2">
        <Label htmlFor="displayName">Display name</Label>
        <Input
          id="displayName"
          type="text"
          value={displayName}
          onChange={(e) => change('displayName', e.target.value)}
          placeholder="e.g., Glucose concentration"
          aria-invalid={Boolean(errors.displayName) || undefined}
        />
        {errors.displayName && <p className="text-sm text-destructive">{errors.displayName}</p>}
      </div>

      <div className="space-y-2">
        <Label htmlFor="defaultUnit">Default unit</Label>
        <Select value={form.defaultUnit} onValueChange={(value) => change('defaultUnit', value)}>
          <SelectTrigger id="defaultUnit">
            <SelectValue placeholder="Select unit…" />
          </SelectTrigger>
          <SelectContent>
            {units?.map((unit) => (
              <SelectItem key={unit.id} value={unit.id}>
                {unit.symbol} ({unit.name})
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label htmlFor="description">Description</Label>
        <textarea
          id="description"
          value={description}
          onChange={(e) => change('description', e.target.value)}
          placeholder="Brief description of the metric..."
          rows={3}
          className={`flex w-full rounded-md border border-input bg-background px-3 py-2 text-base ring-offset-background placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 md:text-sm ${
            errors.description ? 'border-destructive' : ''
          }`}
        />
        <p className="text-xs text-muted-foreground">{description.length}/500 characters</p>
        {errors.description && <p className="text-sm text-destructive">{errors.description}</p>}
      </div>

      <div className="space-y-2">
        <Label htmlFor="category">Measurement category</Label>
        <Select
          value={category}
          onValueChange={(value) => change('category', value as MeasurementCategory)}
        >
          <SelectTrigger id="category">
            <SelectValue placeholder="Select category...">
              {category && !isMeasurementCategory(category) ? 'Unknown category' : undefined}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {CATEGORY_OPTIONS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-2">
          <Label htmlFor="quantityKind">Quantity kind</Label>
          <Select
            value={quantityKind || UNCLASSIFIED}
            onValueChange={(value) =>
              change('quantityKind', value === UNCLASSIFIED ? '' : (value as QuantityKind))
            }
          >
            <SelectTrigger id="quantityKind">
              <SelectValue>
                {quantityKind && !isQuantityKind(quantityKind)
                  ? 'Unknown quantity kind'
                  : undefined}
              </SelectValue>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={UNCLASSIFIED}>Unclassified</SelectItem>
              {QUANTITY_KIND_OPTIONS.map(([value, label]) => (
                <SelectItem key={value} value={value}>
                  {label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <div className="space-y-2">
          <Label htmlFor="species">Species</Label>
          <Input
            id="species"
            type="text"
            value={takesSpecies(quantityKind) ? species : ''}
            onChange={(e) => change('species', e.target.value)}
            disabled={!takesSpecies(quantityKind)}
            placeholder="e.g., glucose"
            aria-invalid={Boolean(errors.species) || undefined}
          />
          {errors.species && <p className="text-sm text-destructive">{errors.species}</p>}
        </div>
      </div>

      <div className="space-y-2">
        <Label htmlFor="analysisRole">Analysis role</Label>
        <Select
          value={analysisRole ?? 'none'}
          onValueChange={(value) =>
            change('analysisRole', value === 'none' ? null : (value as AnalysisRole))
          }
        >
          <SelectTrigger id="analysisRole">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="none">None</SelectItem>
            {Object.entries(ANALYSIS_ROLE_LABELS).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="flex items-center space-x-2">
        <Checkbox
          id="isTimeseries"
          checked={isTimeseries}
          onCheckedChange={(checked) => change('isTimeseries', checked === true)}
        />
        <Label htmlFor="isTimeseries" className="cursor-pointer">
          Time-series data
        </Label>
      </div>

      <div className="space-y-2">
        <Label>Alternative names</Label>
        <AlternativeNamesEditor
          value={alternativeNames}
          onChange={(value) => change('alternativeNames', value)}
        />
      </div>

      <div className="space-y-2">
        <Label>Sub-metrics</Label>
        <SubMetricsEditor value={subMetrics} onChange={(value) => change('subMetrics', value)} />
        <p className="text-xs text-muted-foreground">Drag to reorder by priority.</p>
      </div>

      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-2">
          <Label htmlFor="validationMin">Validation min</Label>
          <Input
            id="validationMin"
            type="number"
            step="any"
            value={validationMin}
            onChange={(e) => change('validationMin', e.target.value)}
            placeholder="Minimum value"
            aria-invalid={Boolean(errors.validationMin) || undefined}
          />
          {errors.validationMin && (
            <p className="text-sm text-destructive">{errors.validationMin}</p>
          )}
        </div>

        <div className="space-y-2">
          <Label htmlFor="validationMax">Validation max</Label>
          <Input
            id="validationMax"
            type="number"
            step="any"
            value={validationMax}
            onChange={(e) => change('validationMax', e.target.value)}
            placeholder="Maximum value"
            aria-invalid={Boolean(errors.validationMax) || undefined}
          />
          {errors.validationMax && (
            <p className="text-sm text-destructive">{errors.validationMax}</p>
          )}
        </div>
      </div>

      <div className="flex justify-end gap-2 pt-4 border-t">
        <Button
          type="button"
          variant="outline"
          onClick={() => onOpenChange(false)}
          disabled={isLoading}
        >
          Cancel
        </Button>
        <Button type="submit" disabled={isLoading}>
          {isLoading ? 'Saving...' : isEditing ? 'Save changes' : 'Create metric'}
        </Button>
      </div>
    </form>
  );
}
