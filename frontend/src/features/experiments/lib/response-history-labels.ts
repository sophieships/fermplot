import type { ResponseHistoryEntry } from '@/lib/api/endpoints/experiment-responses';
import { formatTimestamp } from '@/lib/format-timestamp';
import { balanceDisplay, FRESHNESS_REASON_LABELS, scalarDisplay } from '@/lib/results-display';

function publicationLabel({ publication }: ResponseHistoryEntry): string {
  if (publication === null) return '';
  if (!publication.freshness_reasons.length) return ' · Current';
  return ` · Published · stale: ${publication.freshness_reasons.map((code) => (Object.hasOwn(FRESHNESS_REASON_LABELS, code) ? FRESHNESS_REASON_LABELS[code] : 'unknown reason')).join(', ')}`;
}

export function executionLabel(entry: ResponseHistoryEntry, markers: Map<string, string>): string {
  const science = entry.science;
  const display =
    'output_unit' in science
      ? scalarDisplay(science.scalar, {
          symbol: science.output_unit?.symbol ?? null,
          dimensionless: science.spec.output.dimensionless,
        })
      : balanceDisplay(science.scalar);
  const label = markers.get(entry.analysis_run_id);
  return `${label ? label + ' · ' : ''}${display.text}${display.detail ? ` · ${display.detail}` : ''} · ${formatTimestamp(entry.created_at)}${publicationLabel(entry)}`;
}
