import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { responseAuthoring } from '@/__tests__/fixtures/response';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { analysisChoicesAPI } from '@/lib/api/endpoints/analysis-choices';
import type { ResponseHistoryEntry } from '@/lib/api/endpoints/experiment-responses';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { ResponseHistory } from '../components/response-history';
import { balanceResult, historyEntry, ids } from './study-results-fixtures';

vi.mock('@/lib/api/endpoints/analysis-choices', () => ({
  analysisChoicesAPI: { list: vi.fn() },
}));
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: { history: vi.fn(), diff: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

async function renderHistory(entry: ResponseHistoryEntry) {
  vi.mocked(experimentResponsesAPI.history).mockResolvedValue({
    experiment_id: ids.experiment,
    response_id: ids.response,
    run_id: ids.run,
    entries: [entry],
    total: 1,
    limit: 20,
    offset: 0,
  });
  await renderWithProviders(
    <ResponseHistory
      experimentId={ids.experiment}
      target={{
        runId: ids.run,
        runName: 'Run A',
        responseId: ids.response,
        responseLabel: 'Peak titer',
      }}
      onClose={() => {}}
    />
  );
}

async function executionLabelFor(overrides: Partial<ReturnType<typeof historyEntry>>) {
  await renderHistory(historyEntry({ created_at: '2025-02-19T12:00:00Z', ...overrides }));
  return (await screen.findByText(/^13\.5 frozen g\/L · /, { selector: 'li > p' })).textContent;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('Response history execution label', () => {
  it('shows the change on an execution that no longer holds the pointer', async () => {
    await renderHistory(
      historyEntry({
        publication: null,
        value_change: {
          previous_outcome: 'missing',
          previous_value: null,
          previous_reason: 'no_eligible_observations',
          new_outcome: 'value',
          new_value: 13.5,
          new_reason: null,
          causes: ['data'],
          created_at: '2025-02-19T12:00:00Z',
        },
      })
    );
    expect(
      await screen.findByText(
        /Changed · was No value \(no observation passed the selection\), now 13\.5 · Run data · 19 Feb 2025/
      )
    ).toBeVisible();
  });

  it('prints when the execution was retained in the en-GB form', async () => {
    expect(await executionLabelFor({})).toMatch(
      /^13\.5 frozen g\/L · 19 Feb 2025, \d{2}:\d{2} \S+$/
    );
  });

  it('prints an unparseable retention time as a dash', async () => {
    expect(await executionLabelFor({ created_at: 'not-a-date' })).toBe('13.5 frozen g/L · --');
  });

  it('calls the published result current only while nothing it consumed has changed', async () => {
    expect(
      await executionLabelFor({ created_at: 'not-a-date', publication: { freshness_reasons: [] } })
    ).toBe('13.5 frozen g/L · -- · Current');
  });

  it('names why a stale published result is no longer current', async () => {
    expect(
      await executionLabelFor({
        created_at: 'not-a-date',
        publication: { freshness_reasons: ['run_changed', 'method_changed'] },
      })
    ).toBe(
      '13.5 frozen g/L · -- · Published · stale: the run data changed, the method implementation changed'
    );
  });
  it('gives future scalar and freshness codes neutral history labels', async () => {
    const entry = historyEntry();
    const scalar = entry.science.scalar;
    await renderHistory({
      ...entry,
      created_at: 'not-a-date',
      publication: {
        freshness_reasons: [
          'constructor' as NonNullable<
            ResponseHistoryEntry['publication']
          >['freshness_reasons'][number],
        ],
      },
      science: {
        ...entry.science,
        scalar: {
          ...scalar,
          outcome: 'constructor' as typeof scalar.outcome,
          reason: 'future_reason' as typeof scalar.reason,
          value: null,
        },
      },
    });
    expect(
      await screen.findByText(
        'Unknown outcome · Unknown reason · -- · Published · stale: unknown reason',
        {
          selector: 'li > p',
        }
      )
    ).toBeVisible();
  });
});

describe('Response history release', () => {
  it('names the release that computed an execution', async () => {
    const entry = historyEntry();
    await renderHistory({ ...entry, metadata: { ...entry.metadata, release: 'sha-test' } });
    expect(await screen.findByText('Release sha-test')).toBeInTheDocument();
  });

  it('names no release for an execution computed outside a deployment', async () => {
    await renderHistory(historyEntry());
    await screen.findByText(/^13\.5 frozen g\/L · /, { selector: 'li > p' });
    expect(screen.queryByText(/^Release /)).not.toBeInTheDocument();
  });
});

it('shows the retained growth balance interval', async () => {
  const entry = historyEntry();
  await renderHistory({
    ...entry,
    rate_interval: { interval_low: 0.17, interval_high: 0.23 },
    science: {
      spec: {
        schema_version: 2,
        inputs: { concentration: entry.science.spec.input },
        selection: { ...entry.science.spec.selection, window: { kind: 'all' } },
        calculation: {
          method: 'growth_rate_on_amounts:v1',
          parameters: { max_bracket_gap_hours: 2 },
        },
      },
      scalar: balanceResult({
        method: 'growth_rate_on_amounts:v1',
        unit: '1/h',
        basis: null,
        value: 0.2,
        interval_covers: 'scatter_about_fit',
        interval_withheld: null,
      }),
      input_evidence: entry.science.input_evidence,
      units: [],
      inputs: {},
      convention_version: 2,
      convention_digest: 'a'.repeat(64),
      selected_count: 0,
      run_origin_ts_utc: null,
      run_origin_kind: null,
    },
  });
  await userEvent.click(await screen.findByText('Retained scientific evidence'));
  expect(screen.getByText('Rate interval')).toBeVisible();
  expect(screen.getByText('0.17')).toBeVisible();
  expect(screen.getByText('0.23')).toBeVisible();
});

it('reads choice labels from the register and shows the retained author and level', async () => {
  const entry = historyEntry();
  entry.science.choices = [
    {
      key: 'response_window',
      value: { kind: 'interval', start_hours: 4, end_hours: 8 },
      origin: {
        kind: 'person',
        actor: 'Fixture scientist',
        principal_id: ids.job,
        level: 'response',
        time: '2026-09-05T00:00:00Z',
      },
      non_default: true,
    },
  ];
  vi.mocked(analysisChoicesAPI.list).mockResolvedValue({
    choices: {
      response_window: {
        label: 'Response time window',
        kind: 'default',
        settable_at: ['response'],
        made_before_results: true,
        affects: ['response_results'],
        rule: { id: 'response_whole_run', version: 1, reason: 'Use the whole run.', facts: [] },
      },
    },
    facts: {},
    labels: { kinds: {}, levels: { response: 'Response' }, affects: {}, facts: {} },
    response_authoring: responseAuthoring,
  });

  const user = userEvent.setup();
  await renderHistory(entry);
  const dialog = await screen.findByRole('dialog');
  await user.click(await within(dialog).findByText('Choices'));
  expect(await within(dialog).findByText('Response time window')).toBeVisible();
  expect(within(dialog).getByText(/Fixture scientist · Response/)).toBeVisible();
});
