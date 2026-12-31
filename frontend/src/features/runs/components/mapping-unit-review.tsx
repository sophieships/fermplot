import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { UnitPicker } from '@/components/unit-picker';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import { formatUnitSymbol } from '@/lib/units';

export function UnitCell({
  mapping,
  children,
}: {
  mapping: MetricMapping;
  children?: React.ReactNode;
}): React.ReactElement {
  const labels: Record<string, string> = {
    resolved: 'Mapped unit',
    absent: 'No unit assigned',
    absent_default: 'Metric default',
    explicit_unresolved: 'Unknown unit',
  };
  const label = Object.hasOwn(labels, mapping.unit_resolution)
    ? labels[mapping.unit_resolution]
    : 'Unknown unit resolution';
  const unresolved = ['explicit_unresolved', 'absent', 'absent_default'].includes(
    mapping.unit_resolution
  );
  const unit = formatUnitSymbol(mapping.unit?.symbol);

  return (
    <div className="min-w-36 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        {unit && <span>{unit}</span>}
        <Badge variant={unresolved ? 'outline' : 'secondary'}>{label}</Badge>
      </div>
      <div className="max-w-56 break-words text-xs text-muted-foreground">
        {mapping.unit_symbol_raw === null ? 'No unit in file' : `File: ${mapping.unit_symbol_raw}`}
      </div>
      {unresolved && (
        <div className="max-w-56 text-xs text-muted-foreground">
          Check the file unit before confirming. If missing or unknown,{' '}
          <Link
            className="underline underline-offset-4"
            to="/upload"
            search={{ run_id: mapping.run_id }}
          >
            upload a corrected file
          </Link>
          .
        </div>
      )}
      {children}
    </div>
  );
}

export function UnitConfirm({
  mapping,
  disabled,
  onConfirm,
}: {
  mapping: MetricMapping;
  disabled: boolean;
  onConfirm: (unitId: string) => void;
}): React.ReactElement {
  const [unitId, setUnitId] = useState('');
  // Confirming the unit a profile rule already gives would pin the mapping with no decision.
  const keepsProfileUnit = mapping.resolution_method === 'profile' && unitId === mapping.unit?.id;

  return (
    <div className="flex flex-wrap items-center gap-2 pt-1">
      <UnitPicker
        metricCode={mapping.current_metric?.code ?? null}
        admissibleUnitIds={mapping.admissible_unit_ids}
        value={unitId}
        onValueChange={setUnitId}
        disabled={disabled}
        ariaLabel={`Unit for ${mapping.original_column}`}
      />
      {unitId && !keepsProfileUnit && (
        <Button size="sm" disabled={disabled} onClick={() => onConfirm(unitId)}>
          Confirm and reprocess
        </Button>
      )}
    </div>
  );
}
