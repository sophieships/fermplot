'use client';

import { useEffect, useState } from 'react';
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
import type {
  MeasurementCategory,
  Metric,
  QuantityKind,
  SubMetric,
} from '@/lib/validation/metrics.schema';
import { useMetricMutations } from '../hooks/use-metric-mutations';
import { QUANTITY_KIND_LABELS, takesSpecies } from '../lib/quantity-kinds';
import { AlternativeNamesEditor } from './alternative-names-editor';
import { SubMetricsEditor } from './sub-metrics-editor';

interface MetricFormProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editingMetric?: Metric;
  onSuccess?: () => void;
}

const CATEGORY_OPTIONS = [
  { value: 'process_variable', label: 'Process variable' },
  { value: 'offline_assay', label: 'Offline assay' },
  { value: 'calculated', label: 'Calculated' },
  { value: 'derived', label: 'Derived' },
];

const UNCLASSIFIED = 'unclassified';
const QUANTITY_KIND_OPTIONS = Object.entries(QUANTITY_KIND_LABELS) as [QuantityKind, string][];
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
      displayName: metric.display_name,
      description: metric.description ?? '',
      category: metric.measurement_category ?? ('' as MeasurementCategory | ''),
      molarMass: metric.molar_mass?.toString() ?? '',
      quantityKind: metric.quantity_kind ?? ('' as QuantityKind | ''),
      species: metric.species ?? '',
      isTimeseries: metric.is_timeseries,
      alternativeNames: metric.alternative_names,
      subMetrics: metric.sub_metrics,
      validationMin: metric.validation_min?.toString() ?? '',
      validationMax: metric.validation_max?.toString() ?? '',
    };
  }
  return {
    displayName: '',
    description: '',
    category: '' as MeasurementCategory | '',
    molarMass: '',
    quantityKind: '' as QuantityKind | '',
    species: '',
    isTimeseries: true,
    alternativeNames: [] as string[],
    subMetrics: [] as SubMetric[],
    validationMin: '',
    validationMax: '',
  };
}

export function MetricForm({ open, onOpenChange, editingMetric, onSuccess }: MetricFormProps) {
  const { create, update, isLoading } = useMetricMutations();
  const isEditing = !!editingMetric;

  const [displayName, setDisplayName] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState<MeasurementCategory | ''>('');
  const [molarMass, setMolarMass] = useState('');
  const [quantityKind, setQuantityKind] = useState<QuantityKind | ''>('');
  const [species, setSpecies] = useState('');
  const [isTimeseries, setIsTimeseries] = useState(true);
  const [alternativeNames, setAlternativeNames] = useState<string[]>([]);
  const [subMetrics, setSubMetrics] = useState<SubMetric[]>([]);
  const [validationMin, setValidationMin] = useState('');
  const [validationMax, setValidationMax] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open) return;
    const initial = getInitialFormState(editingMetric);
    setDisplayName(initial.displayName);
    setDescription(initial.description);
    setCategory(initial.category);
    setMolarMass(initial.molarMass);
    setQuantityKind(initial.quantityKind);
    setSpecies(initial.species);
    setIsTimeseries(initial.isTimeseries);
    setAlternativeNames(initial.alternativeNames);
    setSubMetrics(initial.subMetrics);
    setValidationMin(initial.validationMin);
    setValidationMax(initial.validationMax);
    setErrors({});
  }, [open, editingMetric]);

  const validate = (): boolean => {
    const newErrors: Record<string, string> = {};

    if (!displayName.trim()) {
      newErrors.displayName = 'Display name is required';
    }
    if (description.length > 500) {
      newErrors.description = 'Description must be 500 characters or less';
    }

    const molarValue = parseFiniteNumber(molarMass);
    if (molarMass.trim() && (molarValue === null || molarValue <= 0)) {
      newErrors.molarMass =
        molarValue === null ? 'Molar mass must be a number' : 'Molar mass must be greater than 0';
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

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!validate()) return;

    const data = {
      display_name: displayName.trim(),
      description: description.trim() || null,
      measurement_category: category || null,
      molar_mass: parseFiniteNumber(molarMass),
      quantity_kind: quantityKind || null,
      species: takesSpecies(quantityKind) ? species.trim() : null,
      is_timeseries: isTimeseries,
      alternative_names: alternativeNames,
      sub_metrics: subMetrics,
      validation_min: parseFiniteNumber(validationMin),
      validation_max: parseFiniteNumber(validationMax),
    };

    if (isEditing) {
      await update.mutateAsync({ code: editingMetric.code, data });
    } else {
      await create.mutateAsync(data);
    }
    onOpenChange(false);
    onSuccess?.();
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* aria-describedby={undefined}: the form needs no description, and Radix warns unless
          the absence is declared. */}
      <DialogContent
        className="max-h-[90vh] overflow-y-auto sm:max-w-2xl"
        aria-describedby={undefined}
      >
        <DialogHeader>
          <DialogTitle>{isEditing ? 'Edit metric' : 'Create metric'}</DialogTitle>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-6">
          <div className="space-y-2">
            <Label htmlFor="displayName" className="required">
              Display name
            </Label>
            <Input
              id="displayName"
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="e.g., Glucose concentration"
              className={errors.displayName ? 'border-destructive' : ''}
            />
            {errors.displayName && <p className="text-sm text-destructive">{errors.displayName}</p>}
          </div>

          <div className="space-y-2">
            <Label htmlFor="description">Description</Label>
            <textarea
              id="description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Brief description of the metric..."
              rows={3}
              className={`flex w-full rounded-md border border-input bg-background px-3 py-2 text-base ring-offset-background placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50 md:text-sm ${
                errors.description ? 'border-destructive' : ''
              }`}
            />
            <p className="text-xs text-muted-foreground">{description.length}/500 characters</p>
            {errors.description && <p className="text-sm text-destructive">{errors.description}</p>}
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="category">Measurement category</Label>
              <Select
                value={category}
                onValueChange={(value) => setCategory(value as MeasurementCategory)}
              >
                <SelectTrigger id="category">
                  <SelectValue placeholder="Select category..." />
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

            <div className="space-y-2">
              <Label htmlFor="molarMass">Molar Mass (g/mol)</Label>
              <Input
                id="molarMass"
                type="number"
                step="0.01"
                value={molarMass}
                onChange={(e) => setMolarMass(e.target.value)}
                placeholder="e.g., 180.16"
                className={errors.molarMass ? 'border-destructive' : ''}
              />
              {errors.molarMass && <p className="text-sm text-destructive">{errors.molarMass}</p>}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="quantityKind">Quantity kind</Label>
              <Select
                value={quantityKind || UNCLASSIFIED}
                onValueChange={(value) =>
                  setQuantityKind(value === UNCLASSIFIED ? '' : (value as QuantityKind))
                }
              >
                <SelectTrigger id="quantityKind">
                  <SelectValue />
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
                onChange={(e) => setSpecies(e.target.value)}
                disabled={!takesSpecies(quantityKind)}
                placeholder="e.g., glucose"
                className={errors.species ? 'border-destructive' : ''}
              />
              {errors.species && <p className="text-sm text-destructive">{errors.species}</p>}
            </div>
          </div>

          <div className="flex items-center space-x-2">
            <Checkbox
              id="isTimeseries"
              checked={isTimeseries}
              onCheckedChange={(checked) => setIsTimeseries(checked === true)}
            />
            <Label htmlFor="isTimeseries" className="cursor-pointer">
              Time-series data
            </Label>
          </div>

          <div className="space-y-2">
            <Label>Alternative names</Label>
            <AlternativeNamesEditor value={alternativeNames} onChange={setAlternativeNames} />
          </div>

          <div className="space-y-2">
            <Label>Sub-metrics</Label>
            <SubMetricsEditor value={subMetrics} onChange={setSubMetrics} />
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
                onChange={(e) => setValidationMin(e.target.value)}
                placeholder="Minimum value"
                className={errors.validationMin ? 'border-destructive' : ''}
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
                onChange={(e) => setValidationMax(e.target.value)}
                placeholder="Maximum value"
                className={errors.validationMax ? 'border-destructive' : ''}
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
      </DialogContent>
    </Dialog>
  );
}
