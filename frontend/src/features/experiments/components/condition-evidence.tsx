import type { Condition, DesignCatalogUnit, Factor } from '@/lib/api/endpoints/experiment-design';
import { factorUnitLabel } from '../lib/design-utils';

export function ConditionEvidence({
  assignment,
  factor,
  units,
}: {
  assignment?: Condition;
  factor: Factor;
  units: readonly DesignCatalogUnit[];
}) {
  if (!assignment) return <span className="text-muted-foreground">Missing</span>;
  return (
    <div className="space-y-1">
      <p className="font-mono">
        {assignment.value_numeric ?? assignment.value_categorical}
        {assignment.value_numeric !== null &&
          !assignment.factor_version.dimensionless &&
          ` ${factorUnitLabel(assignment.factor_version, units)}`}
      </p>
      <p className="text-muted-foreground text-xs">
        Definition v{assignment.factor_version.version}
        {assignment.factor_version.id !== factor.active_version.id
          ? ' · Earlier definition retained'
          : ''}
      </p>
      {assignment.provenance && (
        <p className="text-xs whitespace-pre-wrap break-words">
          Provenance: {assignment.provenance}
        </p>
      )}
      <details className="text-xs">
        <summary className="cursor-pointer">Recorded evidence</summary>
        <p>
          {assignment.actor} · {assignment.created_at}
        </p>
        {assignment.reason && <p>Reason: {assignment.reason}</p>}
        <p>Factor: {assignment.factor_version.name}</p>
        {assignment.factor_version.levels && (
          <p>Levels: {assignment.factor_version.levels.join(', ')}</p>
        )}
      </details>
    </div>
  );
}
