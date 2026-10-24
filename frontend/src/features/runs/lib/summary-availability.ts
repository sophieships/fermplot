import type { RunSummaryUnavailableReason } from '@/lib/validation/run-summaries.schema';

export function summaryUnavailableLabel(
  reason: RunSummaryUnavailableReason,
  seriesCount: number
): string {
  switch (reason) {
    case 'multiple_series':
      return `Withheld: ${seriesCount} eligible scientific series; choose one explicitly.`;
    case 'no_eligible_series':
      return 'Withheld: no eligible scientific series.';
    case 'no_numeric_measurements':
      return 'No numeric observations in the selected scientific series.';
  }
}
