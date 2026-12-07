import { render, renderHook, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { seriesOf } from '@/__tests__/chart-series';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import { panelSlotColor } from '@/components/charts/metric-panel-option';
import { UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import { artifactChartOption } from '@/lib/render/artifact-chart-option';
import type { RenderOptions } from '@/lib/render/artifact-rendering';
import { renderArtifact } from '@/lib/render/render-artifact';
import { assignRunColorSlots, assignRunStyles } from '@/lib/run-styles';
import { RENDERER_PROFILE, SeriesPayloadSchema } from '@/lib/validation/artifacts.schema';

vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { units: vi.fn(), conditions: vi.fn(), catalogUnits: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'workspace-1' }),
}));

import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import type { components } from '@/lib/api/generated/openapi';
import { CohortStrip } from '../components/cohort-strip';
import { useRunConditions } from '../hooks/use-run-conditions';

const STUDY = 'study-1';
const ETAG = '"experiment:study-1:3"';
const GRAMS_PER_LITER = 'unit-g-per-l';

function assignment(unit: number, setpoint: string): components['schemas']['ConditionRead'] {
  return {
    id: `assignment-${unit}`,
    unit_id: `unit-${unit}`,
    factor_id: 'methanol',
    kind: 'planned',
    value_numeric: setpoint,
    value_categorical: null,
    provenance: null,
    reason: null,
    actor: 'Scientist',
    actor_principal_id: null,
    created_at: '2026-09-05T00:00:00Z',
    factor_version: {
      id: 'methanol-v1',
      name: 'Methanol setpoint',
      kind: 'numeric',
      version: 1,
      levels: null,
      unit_id: GRAMS_PER_LITER,
      dimensionless: false,
    },
  };
}

function study(unitCount: number, setpointOf: (unit: number) => string, pageEtag = ETAG) {
  const units: components['schemas']['PlannedUnitRead'][] = Array.from(
    { length: unitCount },
    (_, index) => ({
      id: `unit-${index + 1}`,
      current_run_id: `run-${index + 1}`,
      label: null,
      position: index + 1,
      sample_role: 'treatment',
      design_role: 'unspecified',
      replicate_kind: 'unspecified',
      block_label: null,
      replicate_group: null,
      placement: null,
      note: null,
      retired_at: null,
    })
  );
  const assignments = units.map((_, index) => assignment(index + 1, setpointOf(index + 1)));
  vi.mocked(experimentDesignAPI.catalogUnits).mockResolvedValue([
    {
      id: GRAMS_PER_LITER,
      name: 'Gram per liter',
      symbol: 'g/L',
      unit_type: 'concentration',
      base_unit_id: null,
    },
  ]);
  vi.mocked(experimentDesignAPI.units).mockResolvedValue({
    data: { units, total: unitCount, limit: 200, offset: 0 },
    etag: ETAG,
  });
  vi.mocked(experimentDesignAPI.conditions).mockImplementation(async (_id, params) => {
    const offset = params.offset ?? 0;
    return {
      data: {
        assignments: assignments.slice(offset, offset + (params.limit ?? 50)),
        total: assignments.length,
        limit: params.limit ?? 50,
        offset,
      },
      etag: pageEtag,
    };
  });
}

function compared(runNumbers: number[], client = createTestQueryClient()) {
  const runIds = runNumbers.map((run) => `run-${run}`);
  const runsById = new Map(runIds.map((id) => [id, { experiment_id: STUDY }]));
  return renderHook(() => useRunConditions(runIds, runsById), {
    wrapper: testQueryWrapper(client),
  });
}

describe('useRunConditions', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('labels twelve runs of one study from a single conditions request', async () => {
    study(12, (unit) => ['0.5', '1.5', '3', '5'][(unit - 1) % 4]);

    const { result } = compared([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);

    await waitFor(() => expect(result.current.size).toBe(12));
    expect(result.current.get('run-1')?.label).toBe('Methanol setpoint: 0.5 g/L');
    expect(result.current.get('run-7')?.label).toBe('Methanol setpoint: 3 g/L');
    expect(result.current.get('run-12')?.label).toBe('Methanol setpoint: 5 g/L');
    expect(result.current.get('run-5')?.key).toBe(result.current.get('run-1')?.key);
    expect(experimentDesignAPI.conditions).toHaveBeenCalledTimes(1);
  });

  it('renders numeric condition labels with a unit only where the factor has one', async () => {
    study(2, () => '3');
    const shift = assignment(2, '5');
    vi.mocked(experimentDesignAPI.conditions).mockResolvedValueOnce({
      data: {
        assignments: [
          assignment(1, '3'),
          {
            ...shift,
            factor_id: 'shift',
            factor_version: {
              ...shift.factor_version,
              id: 'shift-v1',
              name: 'Temperature shift day',
              unit_id: null,
              dimensionless: true,
            },
          },
        ],
        total: 2,
        limit: 200,
        offset: 0,
      },
      etag: ETAG,
    });
    const { result } = compared([1, 2]);
    await waitFor(() => expect(result.current.size).toBe(2));
    const ids = ['run-1', 'run-2'];
    const styles = assignRunStyles(ids, assignRunColorSlots(new Map(), ids), result.current);
    render(
      <CohortStrip
        runs={ids.map((id) => ({ id, name: id, ...styles.get(id)! }))}
        cap={12}
        viewMode="grid"
        slotColor={() => 'black'}
        highlightRunId={null}
        pinnedRunId={null}
        onHover={vi.fn()}
        onFocus={vi.fn()}
        onTogglePin={vi.fn()}
        onRemove={vi.fn()}
        onAddRuns={vi.fn()}
      />
    );

    expect(screen.getByText('Methanol setpoint: 3 g/L')).toBeVisible();
    expect(screen.getByText('Temperature shift day: 5')).toBeVisible();
  });

  it('matches the captured chart colors when factor names sort differently by case', async () => {
    study(3, () => '1');
    const levels = [
      [1, 'pH', '8'],
      [1, 'Temperature', '25'],
      [2, 'pH', '6'],
      [2, 'Temperature', '30'],
    ] as const;
    const assignments = levels.map(([unit, name, value]) => {
      const base = assignment(unit, value);
      return {
        ...base,
        id: `${unit}-${name}`,
        factor_id: name,
        factor_version: {
          ...base.factor_version,
          id: name,
          name,
          unit_id: null,
          dimensionless: true,
        },
      };
    });
    vi.mocked(experimentDesignAPI.conditions).mockResolvedValueOnce({
      data: { assignments, total: 4, limit: 200, offset: 0 },
      etag: ETAG,
    });
    const { result } = compared([1, 2, 3]);
    await waitFor(() => expect(result.current.size).toBe(2));

    const theme = UNSTYLED_CHART_THEME;
    const runIds = ['run-1', 'run-2', 'run-3'];
    const compare = assignRunStyles(runIds, assignRunColorSlots(new Map(), runIds), result.current);
    const compareColors = runIds.map((id) => panelSlotColor(compare.get(id)!.slot, theme));
    const payload = SeriesPayloadSchema.parse(artifactFixture('timeseries-v1-conditions'));
    const render: RenderOptions = {
      width: 1024,
      height: 320,
      theme,
      locale: 'en-US',
      timeZone: 'UTC',
      profile: RENDERER_PROFILE,
    };
    const [chart] = renderArtifact(payload, 'Titer', render).charts;
    const capturedColors = seriesOf(artifactChartOption(chart, render))
      .filter((line) => line.type === 'line')
      .map((line) => line.itemStyle?.color);

    expect(compareColors).toEqual(['blue', 'green', 'magenta']);
    expect(capturedColors).toEqual(['blue', 'green', 'magenta']);
  });

  it('uses the planned value when the first assignment has an unknown kind', async () => {
    study(1, () => '2');
    const inferred = 'inferred' as components['schemas']['ConditionRead']['kind'];
    vi.mocked(experimentDesignAPI.conditions).mockResolvedValueOnce({
      data: {
        assignments: [{ ...assignment(1, '99'), kind: inferred }, assignment(1, '2')],
        total: 2,
        limit: 50,
        offset: 0,
      },
      etag: ETAG,
    });

    const { result } = compared([1]);
    await waitFor(() =>
      expect(result.current.get('run-1')?.label).toBe('Methanol setpoint: 2 g/L')
    );
  });

  it('finds a run whose assignments are past the first page', async () => {
    study(230, (unit) => (unit === 230 ? '7' : '1'));

    const { result } = compared([1, 230]);

    await waitFor(() => expect(result.current.size).toBe(2));
    expect(result.current.get('run-230')?.label).toBe('Methanol setpoint: 7 g/L');
    expect(result.current.get('run-1')?.label).toBe('Methanol setpoint: 1 g/L');
  });

  it('gives no conditions when the study changed between the unit and condition reads', async () => {
    study(2, () => '1', '"experiment:study-1:4"');

    const client = createTestQueryClient();
    const { result } = compared([1, 2], client);

    await waitFor(() => expect(experimentDesignAPI.conditions).toHaveBeenCalled());
    await waitFor(() => expect(client.isFetching()).toBe(0));
    expect(result.current.size).toBe(0);
  });
});
