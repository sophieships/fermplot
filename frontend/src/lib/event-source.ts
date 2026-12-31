import type { KindedRunEventSummary } from './api/endpoints/runs';

export function eventSourceLabel(source: NonNullable<KindedRunEventSummary['source']>) {
  return [source.filename, source.sheet, `row ${source.row}`].filter(Boolean).join(' · ');
}
