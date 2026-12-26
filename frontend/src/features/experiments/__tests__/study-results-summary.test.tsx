import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/__tests__/test-utils';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentDesignAPI, type Factor } from '@/lib/api/endpoints/experiment-design';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { type ResponseSummary, studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { StudyResults } from '../components/study-results';
import { experiment, ids, preparedResponse, study, summary } from './study-results-fixtures';

vi.mock('echarts-for-react/lib/core', () => ({
  default: () => <div data-testid="summary-chart" />,
}));

vi.mock(
  '@/lib/api/endpoints/study-results',
  () =>
    ({
      studyResultsAPI: { matrix: vi.fn(), summary: vi.fn(), exportMatrix: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/study-results')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: {
        list: vi.fn(),
        jobs: vi.fn(),
        job: vi.fn(),
        cancelJob: vi.fn(),
        recompute: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({
      experimentActionsAPI: { references: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { factors: vi.fn(), catalogUnits: vi.fn().mockResolvedValue([]) },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => true,
    retains: () => true,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const summaryRead = vi.mocked(studyResultsAPI.summary);
const lastParams = () => summaryRead.mock.calls.at(-1)![1];
const feedFactor: Factor = {
  id: ids.factor,
  name: 'Feed rate',
  kind: 'numeric',
  position: 1,
  retired_at: null,
  active_version: {
    id: ids.factorVersion,
    version: 1,
    name: 'Feed rate',
    kind: 'numeric',
    unit_id: ids.unit,
    dimensionless: false,
    levels: null,
  },
};

function mockFactors(...factors: Factor[]) {
  vi.mocked(experimentDesignAPI.factors).mockResolvedValue({
    data: { factors, total: factors.length, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
}

// ECharts transformation inside `dynamic` can exhaust findByRole before React renders.
beforeAll(async () => {
  await import('../components/results-summary-plot');
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(studyResultsAPI.matrix).mockResolvedValue(study());
  summaryRead.mockResolvedValue(summary());
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: { responses: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentResponsesAPI.jobs).mockResolvedValue({
    jobs: [],
    total: 0,
    limit: 50,
    offset: 0,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  mockFactors(feedFactor);
});

async function openSummary() {
  const user = userEvent.setup();
  await renderWithProviders(<StudyResults experiment={experiment} active />);
  await screen.findByRole('row', { name: /Run A/ });
  await user.click(screen.getByRole('tab', { name: 'Summary' }));
  await screen.findByRole('region', { name: /Eligible runs for Peak titer/ });
  return user;
}

describe('Descriptive study summary', () => {
  it('shows all-block statistics alongside the block breakdown', async () => {
    const result = summary();
    const [entry] = result.responses;
    summaryRead.mockResolvedValue({
      ...result,
      responses: [
        {
          ...entry,
          overall: {
            ...entry.overall,
            statistics: { run_count: 3, minimum: 11, median: 13.5, maximum: 20, mean: 14.83 },
          },
        },
      ],
    });

    await openSummary();

    expect(
      within(screen.getByRole('region', { name: 'All blocks' })).getByText('14.83 frozen g/L')
    ).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Block Block A' })).toBeInTheDocument();
  });

  it('shows an unfamiliar objective and roles without assigning them known labels', async () => {
    const result = summary();
    const [entry] = result.responses;
    entry.response = { ...entry.response };
    Reflect.set(entry.response, 'objective', '__proto__');
    Reflect.set(entry.blocks[0].roles[0], 'sample_role', 'constructor');
    Reflect.set(result.runs[0], 'sample_role', '__proto__');
    summaryRead.mockResolvedValue(result);

    await openSummary();

    expect(screen.getByRole('region', { name: 'Summary of Peak titer' })).toHaveTextContent(
      'Unknown objective · frozen g/L · 2 eligible of 5 candidates'
    );
    expect(
      within(screen.getByRole('region', { name: 'Block Block A' })).getByText('Unknown role')
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Eligible runs for Peak titer' })).getByText(
        /Unknown role/
      )
    ).toBeInTheDocument();
  });

  it('reads the same selection without a sort and reports every denominator', async () => {
    mockFactors();
    await openSummary();
    expect(lastParams()).toEqual({ limit: 50, offset: 0 });
    const panel = screen.getByRole('region', { name: 'Summary of Peak titer' });
    expect(panel).toHaveTextContent('2 eligible of 5 candidates');
    expect(panel).toHaveTextContent('Reference runs: 1');
    expect(panel).toHaveTextContent('Archived runs: 1');
    expect(panel).toHaveTextContent('Stale values: 1');
  });

  it('shows block statistics and within-block role means as the server computed them', async () => {
    await openSummary();
    const block = screen.getByRole('region', { name: 'Block Block A' });
    expect(block).toHaveTextContent('13.5 frozen g/L');
    expect(block).toHaveTextContent('Treatment');
    expect(block).toHaveTextContent('Control');
    expect(within(block).getAllByText('Median').length).toBe(3);
    expect(within(block).getAllByText('Mean of runs').length).toBe(3);
  });

  it('marks equal dense ranks as tied', async () => {
    await openSummary();
    const table = screen.getByRole('region', { name: /Eligible runs for Peak titer/ });
    expect(within(table).getAllByText('tied')).toHaveLength(2);
    expect(within(table).getByRole('row', { name: /Run A/ })).toHaveTextContent('13.5');
  });

  it('marks a rank tied from the server even when its equal falls on another page', async () => {
    const base = summary();
    const [first, second] = base.responses[0].members;
    summaryRead.mockResolvedValue({
      ...base,
      responses: [
        {
          ...base.responses[0],
          members: [
            { ...first, rank: 50, tied: true },
            { ...second, value: 12, score: '12', rank: 51, tied: false },
          ],
        },
      ],
    });
    await openSummary();
    const table = screen.getByRole('region', { name: /Eligible runs for Peak titer/ });
    expect(within(table).getAllByText('tied')).toHaveLength(1);
    expect(within(table).getByRole('row', { name: /Run A/ })).toHaveTextContent('50tied');
  });

  it('opens a one-factor study grouped by that factor and lets the user clear it', async () => {
    mockFactors({
      ...feedFactor,
      name: 'Methanol setpoint',
      active_version: { ...feedFactor.active_version, name: 'Methanol setpoint' },
    });
    const user = await openSummary();
    expect(screen.getByLabelText('Group by factor')).toHaveDisplayValue('Methanol setpoint');
    expect(screen.getByLabelText('Color by second factor')).toHaveDisplayValue('No second factor');
    expect(summaryRead.mock.calls[0][1]).toEqual({
      limit: 50,
      offset: 0,
      factor_id: ids.factor,
      condition_kind: 'planned',
    });
    await user.selectOptions(screen.getByLabelText('Condition values'), 'recorded');
    await waitFor(() => expect(lastParams().condition_kind).toBe('recorded'));
    await user.selectOptions(screen.getByLabelText('Group by factor'), '');
    await waitFor(() => expect(lastParams()).toEqual({ limit: 50, offset: 0 }));
    expect(screen.getByLabelText('Group by factor')).toHaveDisplayValue('No factor grouping');
  });

  it('opens with the first factor grouped and the second coloring the plot', async () => {
    mockFactors(feedFactor, {
      ...feedFactor,
      id: ids.metric,
      name: 'Temperature shift',
      position: 2,
      active_version: { ...feedFactor.active_version, name: 'Temperature shift' },
    });
    const user = await openSummary();
    expect(screen.getByLabelText('Group by factor')).toHaveDisplayValue('Feed rate');
    expect(screen.getByLabelText('Color by second factor')).toHaveDisplayValue('Temperature shift');
    expect(summaryRead.mock.calls[0][1]).toEqual({
      limit: 50,
      offset: 0,
      factor_id: ids.factor,
      second_factor_id: ids.metric,
      condition_kind: 'planned',
    });
    await user.selectOptions(screen.getByLabelText('Color by second factor'), '');
    await waitFor(() =>
      expect(lastParams()).toEqual({
        limit: 50,
        offset: 0,
        factor_id: ids.factor,
        condition_kind: 'planned',
      })
    );
    await user.selectOptions(screen.getByLabelText('Color by second factor'), ids.metric);
    await waitFor(() => expect(lastParams().second_factor_id).toBe(ids.metric));
    await user.selectOptions(screen.getByLabelText('Condition values'), 'recorded');
    await waitFor(() =>
      expect(lastParams()).toMatchObject({
        second_factor_id: ids.metric,
        condition_kind: 'recorded',
      })
    );
    await user.selectOptions(screen.getByLabelText('Group by factor'), ids.metric);
    await waitFor(() =>
      expect(lastParams()).toEqual({
        limit: 50,
        offset: 0,
        factor_id: ids.metric,
        condition_kind: 'recorded',
      })
    );
    expect(screen.getByLabelText('Color by second factor')).toHaveValue('');
    await user.selectOptions(screen.getByLabelText('Group by factor'), '');
    await waitFor(() => expect(lastParams()).toEqual({ limit: 50, offset: 0 }));
  });

  it('retains the member table beside an accessible complete plot with exact values and pins', async () => {
    const base = summary();
    const response = base.responses[0];
    summaryRead.mockResolvedValue({
      ...base,
      options: { factor_id: ids.factor, second_factor_id: ids.metric, condition_kind: 'recorded' },
      responses: [
        {
          ...response,
          response: {
            ...response.response,
            objective: 'within_range',
            range_low: '10.0001',
            range_high: '10.0002',
          },
          members: response.members.slice(0, 1),
          plot: {
            points: response.members.map((member) => ({
              run_id: member.run_id,
              value: member.value,
              analysis_run_id: member.analysis_run_id,
              analysis_result_id: member.analysis_result_id,
              input_manifest_id: member.input_manifest_id,
              primary: null,
              secondary: null,
            })),
          },
        },
      ],
    });
    const user = await openSummary();
    const plot = await screen.findByRole('region', { name: 'Factor plot for Peak titer' });
    expect(plot).toHaveTextContent('2 run points · 1 run on the table page');
    expect(plot).toHaveTextContent('No recorded primary factor value');
    expect(within(plot).getByRole('list', { name: 'Plot legend' })).toHaveTextContent(
      'No recorded value for second factor'
    );
    const legend = within(plot).getByRole('list', { name: 'Plot legend' });
    expect(legend).toHaveTextContent('Lower limit 10.0001 frozen g/L');
    expect(legend).toHaveTextContent('Upper limit 10.0002 frozen g/L');
    await user.click(within(plot).getByText('Plot data · all 2 eligible runs'));
    const data = within(plot).getByRole('region', { name: 'Complete plot data' });
    expect(within(data).getAllByRole('row')).toHaveLength(3);
    expect(data).toHaveTextContent('Run B');
    await user.click(within(data).getAllByText('Retained pins')[0]);
    expect(data).toHaveTextContent(ids.manifest);
    expect(
      within(screen.getByRole('region', { name: 'Eligible runs for Peak titer' })).queryByText(
        'Run B'
      )
    ).toBeNull();
  });

  it('counts eligible runs with no recorded condition instead of inferring one', async () => {
    const base = summary();
    summaryRead.mockResolvedValue({
      ...base,
      options: { factor_id: ids.factor, condition_kind: 'recorded' },
      responses: [
        {
          ...base.responses[0],
          factor: {
            factor_id: ids.factor,
            condition_kind: 'recorded',
            missing_condition_count: 3,
            groups: [
              {
                block_label: 'Block A',
                factor_version_id: ids.factorVersion,
                factor_name: 'Feed rate',
                value_numeric: '1.50',
                value_categorical: null,
                unit_id: ids.unit,
                dimensionless: false,
                statistics: {
                  run_count: 1,
                  minimum: 13.5,
                  median: 13.5,
                  maximum: 13.5,
                  mean: 13.5,
                },
                roles: [],
              },
            ],
          },
        },
      ],
    });
    await openSummary();
    expect(
      screen.getByText(/Groups by recorded condition · 3 eligible runs have no recorded value/)
    ).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Factor value 1.50' })).toHaveTextContent(
      'Feed rate: 1.50'
    );
  });

  it('omits the rank column for a descriptive response', async () => {
    const base = summary();
    summaryRead.mockResolvedValue({
      ...base,
      responses: [
        {
          ...base.responses[0],
          response: { ...preparedResponse, objective: 'descriptive' },
          members: base.responses[0].members.map((member) => ({
            ...member,
            rank: null,
            score: null,
            tied: false,
          })),
        },
      ],
    });
    await openSummary();
    expect(screen.queryByRole('columnheader', { name: 'Rank' })).toBeNull();
  });

  it('reports inclusive range counts for a within-range objective', async () => {
    const base = summary();
    summaryRead.mockResolvedValue({
      ...base,
      responses: [
        {
          ...base.responses[0],
          response: {
            ...preparedResponse,
            objective: 'within_range',
            range_low: '10',
            range_high: '14',
          },
          blocks: [
            { ...base.responses[0].blocks[0], range_counts: { below: 1, within: 2, above: 0 } },
          ],
          members: base.responses[0].members.map((member) => ({
            ...member,
            rank: null,
            score: null,
            tied: false,
          })),
        },
      ],
    });
    await openSummary();
    expect(screen.getByText('Within range 2 · below 1 · above 0')).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Rank' })).toBeNull();
  });

  it('prints run values on the side of the declared range that its counts put them', async () => {
    const base = summary();
    const [first] = base.responses;
    summaryRead.mockResolvedValue({
      ...base,
      responses: [
        {
          ...first,
          response: {
            ...preparedResponse,
            objective: 'within_range',
            range_low: '10',
            range_high: '14.0625',
          },
          overall: {
            ...first.overall,
            statistics: {
              run_count: 3,
              minimum: 9.9996,
              median: 12.0049,
              maximum: 14.0625,
              mean: 12.02236,
            },
            range_counts: { below: 1, within: 2, above: 0 },
          },
          members: first.members.map((member, index) => ({
            ...member,
            value: index === 0 ? 9.9996 : 14.0625,
            rank: null,
            score: null,
            tied: false,
          })),
        },
      ],
    });
    await openSummary();
    const all = within(screen.getByRole('region', { name: 'All blocks' }));
    const [, ...statistics] = all.getAllByRole('definition').map((item) => item.textContent);
    expect(statistics.slice(0, 4)).toEqual([
      '9.9996 frozen g/L',
      '12 frozen g/L',
      '14.0625 frozen g/L',
      '12.02 frozen g/L',
    ]);
    const members = within(screen.getByRole('region', { name: /Eligible runs for Peak titer/ }));
    expect(members.getByRole('cell', { name: '9.9996 frozen g/L' })).toBeInTheDocument();
  });

  it.each([
    [
      'target',
      '5',
      [
        [5, 1, '0'],
        [4.99998, 2, '0.00002'],
        [5.00003, 3, '0.00003'],
      ],
      ['5', '4.99998', '5.00003'],
    ],
    [
      'target',
      '5',
      [
        [4.999999999999999, 1, '0.000000000000001'],
        [5.000000000000001, 1, '0.000000000000001'],
      ],
      ['4.999999999999999', '5.000000000000001'],
    ],
    [
      'target',
      '5',
      [
        [12.341, 1, '7.341'],
        [12.344, 2, '7.344'],
      ],
      ['12.341', '12.344'],
    ],
    [
      'target',
      '12.35',
      [
        [12.355, 1, '0.005'],
        [12.345, 1, '0.005'],
        [12.341, 2, '0.009'],
        [13.4567, 3, '1.1067'],
      ],
      ['12.355', '12.345', '12.34', '13.46'],
    ],
    [
      'target',
      '0.000000994',
      [
        [9.94e-7, 1, '0.000000000000000000000'],
        [9.939999999999997e-7, 2, '0.0000000000000000000003'],
      ],
      ['9.94e-7', '9.939999999999997e-7'],
    ],
    [
      'maximize',
      null,
      [
        [12.344, 1, '12.344'],
        [9.87654, 3, '9.87654'],
        [12.341, 2, '12.341'],
        [12.341, 2, '12.341'],
      ],
      ['12.344', '9.877', '12.341', '12.341'],
    ],
  ] satisfies [
    ResponseSummary['response']['objective'],
    string | null,
    [number, number, string][],
    string[],
  ][])('prints the values ranked to %s %s apart: %j', async (objective, target, ranked, texts) => {
    const base = summary();
    const [first] = base.responses;
    const run = (index: number) => `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`;
    summaryRead.mockResolvedValue({
      ...base,
      responses: [
        {
          ...first,
          response: { ...preparedResponse, objective, target_value: target },
          members: ranked.map(([value, rank, score], index) => ({
            ...first.members[0],
            run_id: run(index),
            value,
            rank,
            score,
            tied: ranked.filter((other) => other[1] === rank).length > 1,
          })),
        },
      ],
    });
    await openSummary();
    const members = within(screen.getByRole('region', { name: /Eligible runs for Peak titer/ }));
    const rows = members.getAllByRole('row').slice(1);
    expect(rows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual(
      texts.map((text) => `${text} frozen g/L`)
    );
  });
});
