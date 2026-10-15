import { METHOD_LABELS } from '@/features/experiments/lib/response-drafts';
import type { AnalysisRunListItem } from '@/lib/validation/analysis.schema';

const STUDY_RESPONSE_ANALYSIS_TYPE = 'scientific_scalar';

export function analysisRunLabel(
  run: Pick<AnalysisRunListItem, 'analysis_type' | 'method_version'>
): string {
  if (run.analysis_type !== STUDY_RESPONSE_ANALYSIS_TYPE) return run.analysis_type;
  const method = (METHOD_LABELS as Record<string, string | undefined>)[run.method_version];
  return `Study response: ${method ?? run.method_version}`;
}
