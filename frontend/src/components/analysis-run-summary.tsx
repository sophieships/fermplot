import { Link } from '@tanstack/react-router';
import { analysisRunLabel, scalarMethodLabel } from '@/lib/analysis-kinds';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import { formatMeasurement } from '@/lib/format-measurement';
import { humanizeCode } from '@/lib/status';

export function AnalysisRunSummary({ analysis }: { analysis: AnalysisRunListItem }) {
  const study = analysis.study_response;
  const method = study
    ? scalarMethodLabel(analysis.method_version)
    : humanizeCode(analysisRunLabel(analysis));
  const results = analysis.results.length > 0 ? analysis.results : [null];

  return results.map((result) => {
    const metric = result?.variable_display_name ?? result?.variable_code;
    const scalar = result?.scalar_outputs;
    const value = scalar
      ? formatMeasurement(
          typeof scalar.value === 'number' ? scalar.value : null,
          typeof scalar.unit === 'string' ? scalar.unit : null
        )
      : null;
    const name = study?.response_label ?? metric;
    return (
      <div key={result?.id ?? analysis.id} className="min-w-0 text-sm wrap-break-word">
        <span className="font-medium">{[name, method, value].filter(Boolean).join(' · ')}</span>
        {study && (
          <>
            {' · '}
            <Link
              to="/experiments/$id"
              params={{ id: study.experiment_id }}
              search={{ tab: 'results' }}
              className="text-primary underline underline-offset-4 hover:text-primary/80"
            >
              {study.experiment_name}
            </Link>
            {metric && metric !== name && <div className="text-muted-foreground">{metric}</div>}
          </>
        )}
      </div>
    );
  });
}
