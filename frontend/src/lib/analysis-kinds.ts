import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import { METHOD_LABELS } from '@/lib/response-method-labels';

const STUDY_RESPONSE_ANALYSIS_TYPE = 'scientific_scalar';

export function scalarMethodLabel(methodVersion: string): string {
  const method = (METHOD_LABELS as Record<string, string | undefined>)[methodVersion];
  return method ?? methodVersion;
}

export function analysisRunLabel(
  run: Pick<AnalysisRunListItem, 'analysis_type' | 'method_version'>
): string {
  if (run.analysis_type !== STUDY_RESPONSE_ANALYSIS_TYPE) return run.analysis_type;
  return `Study response: ${scalarMethodLabel(run.method_version)}`;
}
