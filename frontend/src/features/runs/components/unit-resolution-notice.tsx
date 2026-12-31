import { Alert, AlertDescription } from '@/components/ui/alert';
import type { RunDataUnresolvedUnit, RunDataWarning } from '@/lib/api/endpoints/runs';
import type { AssayExclusionReason, AssayOverlayExclusion } from '@/lib/assay-overlay';
import { formatCount } from '@/lib/format-number';
import { formatUnitSymbol } from '@/lib/units';

interface UnitResolutionNoticeProps {
  warnings: readonly RunDataWarning[];
  excludedAssays: readonly AssayOverlayExclusion[];
  displayedColumns?: readonly string[];
}

function unresolvedColumns(warnings: readonly RunDataWarning[]): RunDataUnresolvedUnit[] {
  return warnings
    .filter((warning) => warning.code === 'unit_unresolved')
    .flatMap((warning) => warning.detail)
    .filter((entry): entry is RunDataUnresolvedUnit => 'column_name' in entry);
}

const COLUMN_SENTENCE: Record<RunDataUnresolvedUnit['reason'], string> = {
  unresolved: 'This symbol matches no unit in the catalogue',
  incompatible:
    'These columns report a unit from a different dimension than the metric measures, so their readings are kept out of the plot in the unit they reported',
};

const COLUMN_ORDER: readonly RunDataUnresolvedUnit['reason'][] = ['unresolved', 'incompatible'];

function columnLabel(column: RunDataUnresolvedUnit): string {
  const symbol = formatUnitSymbol(column.unit_symbol);
  const suffix = symbol ? ` (${symbol})` : '';
  return `${column.column_name}${suffix}: ${formatCount(column.row_count)} rows`;
}

const EXCLUSION_SENTENCE: Record<AssayExclusionReason, string> = {
  unconvertible:
    'These assay results could not be converted to their analyte’s canonical unit, so they are not overlaid',
  identity_unresolved:
    'These assay results have no resolved acquisition or observation identity and are not plotted',
  no_numeric_value: 'These assay results have no eligible numeric value and are not plotted',
  no_sample_time:
    'These assay results have no sample time that can be placed on this axis and are not plotted',
};

const EXCLUSION_ORDER: readonly AssayExclusionReason[] = [
  'unconvertible',
  'identity_unresolved',
  'no_numeric_value',
  'no_sample_time',
];

function exclusionLabel(exclusion: AssayOverlayExclusion): string {
  const symbols = exclusion.unitSymbols
    .map((symbol) => formatUnitSymbol(symbol))
    .filter((symbol): symbol is string => symbol !== null)
    .join(', ');
  const suffix = symbols ? ` (${symbols})` : '';
  return `${exclusion.metricCode}${suffix}: ${formatCount(exclusion.count)} results`;
}

/** Source-unit warnings and assay points that cannot be placed on a scientific axis. */
export function UnitResolutionNotice({
  warnings,
  excludedAssays,
  displayedColumns = [],
}: UnitResolutionNoticeProps) {
  const columns = unresolvedColumns(warnings).filter(
    (column) => column.reason !== 'unresolved' || !displayedColumns.includes(column.column_name)
  );
  const mixed = warnings.filter((warning) => warning.code === 'unit_mismatch');
  const gaps = warnings.filter((warning) => warning.code === 'import_gap');
  if (!columns.length && !excludedAssays.length && !mixed.length && !gaps.length) return null;

  return (
    <Alert variant="warning" size="compact" data-testid="unit-resolution-notice">
      <AlertDescription className="block">
        {gaps.map((warning) => (
          <span key={warning.code} className="block">
            {warning.message}
          </span>
        ))}
        {mixed.map((warning) => (
          <span className="block" key={warning.code}>
            Different stored units are plotted in separate series; values are not converted:{' '}
            {warning.detail
              .filter((entry) => 'units' in entry)
              .map(
                (entry) =>
                  `${entry.metric} (${entry.units.map((unit) => formatUnitSymbol(unit) ?? 'no unit').join(', ')})`
              )
              .join('; ')}
            .
          </span>
        ))}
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
