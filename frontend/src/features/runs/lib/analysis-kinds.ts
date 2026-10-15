import { METHOD_LABELS } from '@/features/experiments/lib/response-drafts';
import type { AnalysisRunListItem } from '@/lib/validation/analysis.schema';

// `publish_retained_scalar` (`backend/app/services/retained_execution.py`) writes one per study
// response evaluation and no derived metric, so these runs neither fill nor explain that table.
const STUDY_RESPONSE_ANALYSIS_TYPE = 'scientific_scalar';

export function producesDerivedMetrics(run: Pick<AnalysisRunListItem, 'analysis_type'>): boolean {
  return run.analysis_type !== STUDY_RESPONSE_ANALYSIS_TYPE;
}

export function analysisRunLabel(
  run: Pick<AnalysisRunListItem, 'analysis_type' | 'method_version'>
): string {
  if (producesDerivedMetrics(run)) return run.analysis_type;
  const method = (METHOD_LABELS as Record<string, string | undefined>)[run.method_version];
  return `Study response: ${method ?? run.method_version}`;
}
