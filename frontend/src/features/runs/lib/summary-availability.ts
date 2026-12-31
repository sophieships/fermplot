import type { RunSummaryUnavailableReason } from '@/lib/api/endpoints/runs';

export function summaryUnavailableLabel(
  reason: RunSummaryUnavailableReason,
  seriesCount: number
): string {
  switch (reason) {
    case 'multiple_series':
      return `Withheld: ${seriesCount} eligible scientific series; choose one explicitly.`;
    case 'no_eligible_series':
      return 'Withheld: no eligible scientific series.';
    case 'import_gap':
      return 'Some readings were left out. Check the run’s data sources.';
    case 'no_numeric_measurements':
      return 'No numeric observations in the selected scientific series.';
  }
}
