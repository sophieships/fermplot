"use client";

import { useState, useEffect } from 'react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Button } from '@/components/ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Checkbox } from '@/components/ui/checkbox';
import { AlternativeNamesEditor } from './alternative-names-editor';
import { SubMetricsEditor } from './sub-metrics-editor';
import { useMetricMutations } from '../hooks/use-metric-mutations';
import { Metric, MeasurementCategory, SubMetric } from '@/lib/validation/metrics.schema';

interface MetricFormProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editingMetric?: Metric;
  onSuccess?: () => void;
}

const CATEGORY_OPTIONS = [
  { value: 'process_variable', label: 'Process Variable' },
  { value: 'offline_assay', label: 'Offline Assay' },
  { value: 'calculated', label: 'Calculated' },
  { value: 'derived', label: 'Derived' },
];

export function MetricForm({ open, onOpenChange, editingMetric, onSuccess }: MetricFormProps) {
  const { create, update, isLoading } = useMetricMutations();
  const isEditing = !!editingMetric;

  const [displayName, setDisplayName] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState<MeasurementCategory | ''>('');
  const [molarMass, setMolarMass] = useState('');
  const [isTimeseries, setIsTimeseries] = useState(true);
  const [alternativeNames, setAlternativeNames] = useState<string[]>([]);
  const [subMetrics, setSubMetrics] = useState<SubMetric[]>([]);
  const [validationMin, setValidationMin] = useState('');
  const [validationMax, setValidationMax] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});

  const parseFiniteNumber = (value: string) => {
    const trimmed = value.trim();
    if (!trimmed) {
      return null;
    }
    const parsed = Number(trimmed);
    return Number.isFinite(parsed) ? parsed : null;
  };

  useEffect(() => {
    if (open) {
      if (editingMetric) {
        setDisplayName(editingMetric.display_name);
        setDescription(editingMetric.description ?? '');
        setCategory(editingMetric.measurement_category ?? '');
        setMolarMass(editingMetric.molar_mass?.toString() ?? '');
        setIsTimeseries(editingMetric.is_timeseries);
        setAlternativeNames(editingMetric.alternative_names);
        setSubMetrics(editingMetric.sub_metrics);
        setValidationMin(editingMetric.validation_min?.toString() ?? '');
        setValidationMax(editingMetric.validation_max?.toString() ?? '');
      } else {
        setDisplayName('');
        setDescription('');
        setCategory('');
        setMolarMass('');
        setIsTimeseries(true);
        setAlternativeNames([]);
        setSubMetrics([]);
        setValidationMin('');
        setValidationMax('');
      }
      setErrors({});
    }
  }, [open, editingMetric]);

  const validate = (): boolean => {
    const newErrors: Record<string, string> = {};

    if (!displayName.trim()) {
      newErrors.displayName = 'Display name is required';
    }

    if (description.length > 500) {
      newErrors.description = 'Description must be 500 characters or less';
    }

    if (molarMass.trim()) {
      const molarValue = parseFiniteNumber(molarMass);
      if (molarValue === null) {
        newErrors.molarMass = 'Molar mass must be a number';
      } else if (molarValue < 0) {
        newErrors.molarMass = 'Molar mass must be positive';
      }
    }

    let minVal: number | null = null;
    let maxVal: number | null = null;

    if (validationMin.trim()) {
      minVal = parseFiniteNumber(validationMin);
      if (minVal === null) {
        newErrors.validationMin = 'Minimum must be a number';
      }
    }

    if (validationMax.trim()) {
      maxVal = parseFiniteNumber(validationMax);
      if (maxVal === null) {
        newErrors.validationMax = 'Maximum must be a number';
      }
    }

    if (minVal !== null && maxVal !== null && maxVal <= minVal) {
      newErrors.validationMax = 'Maximum must be greater than minimum';
    }

    setErrors(newErrors);
    return Object.keys(newErrors).length === 0;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();

    if (!validate()) {
      return;
    }

    const data = {
      display_name: displayName.trim(),
      description: description.trim() || null,
      measurement_category: category || null,
      molar_mass: parseFiniteNumber(molarMass),
      is_timeseries: isTimeseries,
      alternative_names: alternativeNames,
      sub_metrics: subMetrics,
      validation_min: parseFiniteNumber(validationMin),
      validation_max: parseFiniteNumber(validationMax),
    };

    try {
      if (isEditing) {
        await update.mutateAsync({ code: editingMetric.code, data });
      } else {
        await create.mutateAsync(data);
      }
      onOpenChange(false);
      onSuccess?.();
    } catch (error) {
      // Toast shown by mutation onError; log for debugging
      console.error('Form submission failed:', error);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{isEditing ? 'Edit Metric' : 'Create Metric'}</DialogTitle>
          <DialogDescription>
            {isEditing
              ? 'Update the metric details below.'
              : 'Fill in the details to create a new metric.'}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-6">
          <div className="space-y-2">
            <Label htmlFor="displayName" className="required">
              Display Name
            </Label>
            <Input
              id="displayName"
              type="text"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="e.g., Glucose Concentration"
              className={errors.displayName ? 'border-destructive' : ''}
            />
            {errors.displayName && (
              <p className="text-sm text-destructive">{errors.displayName}</p>
            )}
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
            <p className="text-xs text-muted-foreground">
              {description.length}/500 characters
            </p>
            {errors.description && (
              <p className="text-sm text-destructive">{errors.description}</p>
            )}
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="category">Measurement Category</Label>
              <Select value={category} onValueChange={(value) => setCategory(value as MeasurementCategory)}>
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
              {errors.molarMass && (
                <p className="text-sm text-destructive">{errors.molarMass}</p>
              )}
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
            <Label>Alternative Names</Label>
            <AlternativeNamesEditor value={alternativeNames} onChange={setAlternativeNames} />
            <p className="text-xs text-muted-foreground">
              Add alternative names or synonyms for this metric
            </p>
          </div>

          <div className="space-y-2">
            <Label>Sub-metrics</Label>
            <SubMetricsEditor value={subMetrics} onChange={setSubMetrics} />
            <p className="text-xs text-muted-foreground">
              Add related sub-metrics and drag to reorder by priority
            </p>
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label htmlFor="validationMin">Validation Min</Label>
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
              <Label htmlFor="validationMax">Validation Max</Label>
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
              {isLoading ? 'Saving...' : isEditing ? 'Save Changes' : 'Create Metric'}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
