'use client';

import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';
import {
  IconEdit,
  IconTrash,
  IconCheck,
  IconAlertCircle,
} from '@tabler/icons-react';
import { useMetricDetail } from '../hooks/use-metric-detail';
import type { MeasurementCategory } from '@/lib/validation/metrics.schema';

interface MetricDetailPanelProps {
  metricCode: string;
  onEdit: () => void;
  onDelete: (code: string) => void;
}

const CATEGORY_LABELS: Record<MeasurementCategory, string> = {
  process_variable: 'Process Variable',
  offline_assay: 'Offline Assay',
  calculated: 'Calculated',
  derived: 'Derived',
};

function MetricDetailSkeleton() {
  return (
    <div className="space-y-6 p-6">
      <div className="space-y-2">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-4 w-32" />
        <div className="flex gap-2">
          <Skeleton className="h-6 w-24" />
          <Skeleton className="h-6 w-24" />
        </div>
      </div>
      <Separator />
      <Skeleton className="h-20 w-full" />
      <Skeleton className="h-32 w-full" />
    </div>
  );
}

function MetricDetailError() {
  return (
    <div className="flex items-center justify-center p-12">
      <div className="text-center space-y-2">
        <IconAlertCircle className="h-12 w-12 text-muted-foreground mx-auto" />
        <h3 className="text-lg font-semibold">Failed to load metric</h3>
        <p className="text-sm text-muted-foreground">
          The metric could not be found or there was an error loading it.
        </p>
      </div>
    </div>
  );
}

export function MetricDetailPanel({
  metricCode,
  onEdit,
  onDelete,
}: MetricDetailPanelProps) {
  const { data: metric, isLoading, error } = useMetricDetail(metricCode);

  if (isLoading) return <MetricDetailSkeleton />;
  if (error || !metric) return <MetricDetailError />;

  return (
    <div className="space-y-6 p-6">
      {/* Header */}
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-2xl font-semibold">{metric.display_name}</h2>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={onEdit}>
              <IconEdit className="h-4 w-4 mr-2" />
              Edit
            </Button>
            <Button
              variant="destructive"
              size="sm"
              onClick={() => onDelete(metric.code)}
            >
              <IconTrash className="h-4 w-4 mr-2" />
              Delete
            </Button>
          </div>
        </div>
        <p className="text-sm text-muted-foreground font-mono">{metric.code}</p>
        <div className="flex gap-2">
          {metric.measurement_category && (
            <Badge variant="secondary">
              {CATEGORY_LABELS[metric.measurement_category]}
            </Badge>
          )}
          {!metric.is_reviewed && (
            <Badge
              variant="outline"
              className="border-amber-500 text-amber-600"
            >
              <IconAlertCircle className="h-3 w-3 mr-1" />
              Needs Review
            </Badge>
          )}
          {metric.is_reviewed && (
            <Badge variant="outline" className="border-green-500 text-green-600">
              <IconCheck className="h-3 w-3 mr-1" />
              Reviewed
            </Badge>
          )}
        </div>
      </div>

      <Separator />

      {/* Description */}
      {metric.description && (
        <section>
          <h3 className="text-sm font-medium mb-2">Description</h3>
          <p className="text-sm text-muted-foreground">{metric.description}</p>
        </section>
      )}

      {/* Properties */}
      <section>
        <h3 className="text-sm font-medium mb-3">Properties</h3>
        <dl className="grid grid-cols-2 gap-4 text-sm">
          <div>
            <dt className="text-muted-foreground">Type</dt>
            <dd className="font-medium">
              {metric.is_timeseries ? 'Time Series' : 'Point Measurement'}
            </dd>
          </div>
          {metric.molar_mass != null && (
            <div>
              <dt className="text-muted-foreground">Molar Mass</dt>
              <dd className="font-medium">{metric.molar_mass} g/mol</dd>
            </div>
          )}
          {(metric.validation_min != null || metric.validation_max != null) && (
            <div>
              <dt className="text-muted-foreground">Valid Range</dt>
              <dd className="font-medium">
                {metric.validation_min != null ? metric.validation_min : '-∞'} to{' '}
                {metric.validation_max != null ? metric.validation_max : '∞'}
              </dd>
            </div>
          )}
        </dl>
      </section>

      {/* Alternative Names */}
      <section>
        <h3 className="text-sm font-medium mb-2">Alternative Names</h3>
        {metric.alternative_names.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {metric.alternative_names.map((name) => (
              <Badge key={name} variant="outline">
                {name}
              </Badge>
            ))}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No alternative names</p>
        )}
      </section>

      {/* Sub-Metrics */}
      {metric.sub_metrics.length > 0 && (
        <section>
          <h3 className="text-sm font-medium mb-2">Sub-Metrics</h3>
          <ol className="list-decimal list-inside space-y-1 text-sm">
            {metric.sub_metrics
              .sort((a, b) => a.priority - b.priority)
              .map((sub) => (
                <li key={sub.code}>
                  {sub.display_name}
                  <span className="text-muted-foreground ml-2">
                    ({sub.code})
                  </span>
                </li>
              ))}
          </ol>
        </section>
      )}

      <Separator />

      {/* Metadata */}
      <section className="text-xs text-muted-foreground space-y-1">
        <p>Created: {new Date(metric.created_at).toLocaleDateString()}</p>
        <p>Updated: {new Date(metric.updated_at).toLocaleDateString()}</p>
      </section>
    </div>
  );
}
