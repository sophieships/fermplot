'use client';

import { Alert, AlertDescription } from '@/components/ui/alert';
import type {
  AssayExclusionReason,
  AssayOverlayExclusion,
} from '@/features/runs/lib/run-panel-data';
import { formatUnitSymbol } from '@/lib/units';
import type { RunDataUnresolvedUnit, RunDataWarning } from '@/lib/validation/runs.schema';

interface UnitResolutionNoticeProps {
  warnings: readonly RunDataWarning[];
  excludedAssays: readonly AssayOverlayExclusion[];
}

function unresolvedColumns(warnings: readonly RunDataWarning[]): RunDataUnresolvedUnit[] {
  return warnings
    .filter((warning) => warning.code === 'unit_unresolved')
    .flatMap((warning) => warning.detail)
    .filter((entry): entry is RunDataUnresolvedUnit => 'column_name' in entry);
}

const COLUMN_SENTENCE: Record<RunDataUnresolvedUnit['reason'], string> = {
  unresolved:
    'These columns report a unit symbol that matches no unit, so their readings are kept out of the plot with the reported symbol intact',
  incompatible:
    'These columns report a unit from a different dimension than the metric measures, so their readings are kept out of the plot in the unit they reported',
};

const COLUMN_ORDER: readonly RunDataUnresolvedUnit['reason'][] = ['unresolved', 'incompatible'];

function columnLabel(column: RunDataUnresolvedUnit): string {
  const symbol = formatUnitSymbol(column.unit_symbol);
  const suffix = symbol ? ` (${symbol})` : '';
  return `${column.column_name}${suffix}: ${column.row_count.toLocaleString()} rows`;
}

const EXCLUSION_SENTENCE: Record<AssayExclusionReason, string> = {
  unconvertible:
    'These assay results could not be converted to their analyte’s canonical unit, so they are not overlaid',
  axis_unit_mismatch:
    'These assay results are in a unit their metric’s axis does not state, and no conversion to it was available, so they are not overlaid',
  no_reported_unit:
    'These assay results report no unit, and their metric’s axis states one, so they are not overlaid',
};

const EXCLUSION_ORDER: readonly AssayExclusionReason[] = [
  'unconvertible',
  'axis_unit_mismatch',
  'no_reported_unit',
];

function exclusionLabel(exclusion: AssayOverlayExclusion): string {
  const symbols = exclusion.unitSymbols
    .map((symbol) => formatUnitSymbol(symbol))
    .filter((symbol): symbol is string => symbol !== null)
    .join(', ');
  const suffix = symbols ? ` (${symbols})` : '';
  return `${exclusion.metricCode}${suffix}: ${exclusion.count.toLocaleString()} results`;
}

/** What the plot is not showing for a unit reason; other omissions are not counted here. */
export function UnitResolutionNotice({ warnings, excludedAssays }: UnitResolutionNoticeProps) {
  const columns = unresolvedColumns(warnings);
  const mixed = warnings.filter((warning) => warning.code === 'unit_mismatch');
  if (columns.length === 0 && excludedAssays.length === 0 && mixed.length === 0) return null;

  return (
    <Alert variant="warning" className="px-3 py-2" data-testid="unit-resolution-notice">
      <AlertDescription className="block">
        {mixed.map((warning) => <span className="block" key={warning.code}>
          Different stored units are plotted in separate series; values are not converted: {warning.detail.filter((entry) => 'units' in entry).map((entry) => `${entry.metric} (${entry.units.map((unit) => formatUnitSymbol(unit) ?? 'no unit').join(', ')})`).join('; ')}.
        </span>)}
        {COLUMN_ORDER.map((reason) => {
          const group = columns.filter((column) => column.reason === reason);
          if (group.length === 0) return null;
          return (
            <span className="block" key={reason}>
              {COLUMN_SENTENCE[reason]}: {group.map(columnLabel).join('; ')}.
            </span>
          );
        })}
        {EXCLUSION_ORDER.map((reason) => {
          const group = excludedAssays.filter((exclusion) => exclusion.reason === reason);
          if (group.length === 0) return null;
          return (
            <span className="block" key={reason}>
              {EXCLUSION_SENTENCE[reason]}: {group.map(exclusionLabel).join('; ')}.
            </span>
          );
        })}
      </AlertDescription>
    </Alert>
  );
}
