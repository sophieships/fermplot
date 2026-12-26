import { describe, expect, it } from 'vitest';
import { artifactFixture, artifactRenderOptions as options } from '@/__tests__/artifact-fixtures';
import { ResponseTablePayloadSchema } from '@/lib/validation/artifacts.schema';
import { renderArtifact } from '../render-artifact';

describe('response table rendering', () => {
  it('lays the retained scalars out with their exact values and freshness', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const rendering = renderArtifact(payload, 'Matrix', options);
    const table = rendering.tables[0];
    expect(table.columns.map((column) => column.label)).toEqual(['Run', 'Mean']);
    expect(table.rows.map((row) => row.cells[1].value)).toEqual([3, 6]);
    expect(table.rows[0].cells[1].text).toBe('3 g/L-artifact');
    expect(table.rows[0].cells[1].status?.label).toBe('Current');
    expect(table.rows[0].cells[0].detail).toContain('Control');
  });

  it('prints a saved value on its side of the filter that admitted it', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const { matrix } = payload;
    matrix.rows[0].cells[0].scalar!.value = 39.9996;
    const saved = () => renderArtifact(payload, 'Matrix', options).tables[0].rows[0].cells[1].text;
    expect(saved()).toBe('40 g/L-artifact');
    matrix.selection.value_filter = {
      kind: 'response',
      response_id: matrix.responses[0].id,
      operator: 'lt',
      value: '40',
    };
    expect(saved()).toBe('39.9996 g/L-artifact');

    matrix.rows[0].cells[0].scalar!.value = 9.94e-7;
    matrix.selection.value_filter = {
      ...matrix.selection.value_filter,
      operator: 'lte',
      value: '9.94e-7',
    };
    expect(saved()).toBe('9.94e-7 g/L-artifact');
    matrix.rows[0].cells[0].scalar!.value = 9.939999999999997e-7;
    expect(saved()).toBe('9.939999999999997e-7 g/L-artifact');
  });

  it('shows a factor value without its version and marks recorded conditions in the header', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const { matrix } = payload;
    const [row] = matrix.rows;
    const column = {
      factor_id: matrix.experiment_id,
      factor_version_id: '6377c648-1536-4c9a-b14d-dadf6de36aa2',
      factor_name: 'Methanol setpoint',
      kind: 'numeric' as const,
      unit_id: null,
      dimensionless: true,
    };
    matrix.factor_columns = [column];
    for (const [kind, header] of [
      ['planned', 'Methanol setpoint'],
      ['recorded', 'Methanol setpoint (recorded)'],
    ] as const) {
      matrix.selection.condition_kind = kind;
      row.unit!.conditions = [
        {
          ...column,
          id: row.id,
          kind,
          value_numeric: '3',
          value_categorical: null,
          provenance: null,
          reason: null,
        },
      ];
      const table = renderArtifact(payload, 'Matrix', options).tables[0];
      const index = table.columns.findIndex((entry) => entry.label === header);
      const cell = table.rows[0].cells[index];
      expect(cell.text).toBe('3');
      expect(cell.detail ?? null).toBeNull();
    }
  });

  it('reports coverage and the resolved cohort', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const rendering = renderArtifact(payload, 'Matrix', options);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts.Coverage).toBe('2 of 2 cells carry a value');
    expect(facts.Cohort).toBe(
      '2 experiment runs, 0 references, 0 planned units without an execution'
    );
    expect(facts['Approved plan']).toBe('registered');
    expect(facts['Response specifications']).toBe('Mean v1');
    expect(rendering.notices).toHaveLength(0);
  });

  it('renders the saved filter coverage and each excluded run using its retained reason', () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const matrix = payload.matrix;
    const stored = ResponseTablePayloadSchema.parse({
      ...payload,
      matrix: {
        ...matrix,
        rows: [],
        resolved_run_ids: [],
        filtered_runs: 0,
        filter_coverage: {
          evaluated_runs: 0,
          not_evaluable_runs: 2,
          exclusions: [
            {
              run_id: matrix.rows[0].id,
              run_name: 'B21',
              reason: {
                kind: 'response',
                freshness: 'stale',
                freshness_reasons: ['spec_changed'],
                unavailable_reason: null,
                outcome_reason: null,
                failure_code: null,
              },
            },
            {
              run_id: matrix.rows[1].id,
              run_name: 'B22',
              reason: {
                kind: 'response',
                freshness: 'current',
                freshness_reasons: [],
                unavailable_reason: null,
                outcome_reason: 'phase_binding_missing',
                failure_code: null,
              },
            },
          ],
        },
      },
    });
    const rendering = renderArtifact(stored, 'Matrix', options);
    const facts = Object.fromEntries(rendering.facts.map((fact) => [fact.label, fact.value]));
    expect(facts['Table filter']).toBe('0 matched · 0 evaluated · 2 not evaluable');
    expect(rendering.notices[0].message).toBe('No runs could be evaluated for this table filter.');
    const exclusions = rendering.tables.find((table) => table.caption === 'Runs not evaluable');
    expect(exclusions?.rows.map((row) => row.cells.map((cell) => cell.text))).toEqual([
      ['B21', 'Stale: the definition changed'],
      ['B22', 'This run has no bound phase'],
    ]);
  });

  it('marks a cell with no published computation as missing', () => {
    const document = artifactFixture('response-table-v1') as {
      matrix: { rows: { cells: { scalar: unknown; freshness: string }[] }[] };
    };
    document.matrix.rows[1].cells[0].scalar = null;
    document.matrix.rows[1].cells[0].freshness = 'uncomputed';
    const rendering = renderArtifact(ResponseTablePayloadSchema.parse(document), 'Matrix', options);
    const cell = rendering.tables[0].rows[1].cells[1];
    expect(cell.value).toBeNull();
    expect(cell.status?.label).toBe('Not computed');
    expect(rendering.notices.map((notice) => notice.code)).toContain('missing_cells');
  });
});
