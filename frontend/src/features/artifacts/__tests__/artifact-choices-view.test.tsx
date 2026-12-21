import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  artifactRead,
  ids,
  materializationRead,
  versionedDetail,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { responseAuthoring } from '@/__tests__/fixtures/response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { analysisChoicesAPI } from '@/lib/api/endpoints/analysis-choices';
import { type ArtifactChoiceEvidence, artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { KpiPayloadSchema, ResponseTablePayloadSchema } from '@/lib/validation/artifacts.schema';
import ArtifactDetailView from '../artifact-detail-view';

vi.mock('@/lib/api/endpoints/artifacts', () => ({
  artifactsAPI: { get: vi.fn(), requests: vi.fn() },
}));
vi.mock('@/lib/api/endpoints/analysis-choices', () => ({
  analysisChoicesAPI: { list: vi.fn() },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'viewer' } },
    isSwitching: false,
  }),
}));

const read = vi.mocked(artifactsAPI.get);

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(artifactsAPI.requests).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
});

function render() {
  return renderAt(`/artifacts/${ids.artifact}`, <ArtifactDetailView artifactId={ids.artifact} />, {
    wrapper: testQueryWrapper(),
  });
}

function choiceEvidence(resultId: string): ArtifactChoiceEvidence {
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
  return {
    choices: [
      {
        record: {
          key: 'response_window',
          value: { kind: 'interval', start_hours: 0, end_hours: 1 },
          origin: {
            kind: 'person',
            actor: 'Fixture scientist',
            principal_id: ids.principal,
            level: 'response',
            time: '2026-09-05T00:00:00Z',
          },
          non_default: true,
        },
        value_count: 1,
      },
    ],
    values: { [resultId]: { non_default_choices: ['response_window'], record_indices: [0] } },
    choices_not_recorded: 1,
  };
}

describe('saved artifact choices', () => {
  it.each(['planned', 'recorded', undefined])(
    'only offers review for a planned treatment statistic (source %s)',
    async (condition_kind) => {
      const payload = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
      const saved = materializationRead({ payload: { ...payload, treatments: [] } });
      saved.input_manifest.selection = { cohort_complete: true, selection: { condition_kind } };
      read.mockResolvedValue(
        versionedDetail({
          artifact: artifactRead({ kind: payload.kind }),
          head_materialization: saved,
        })
      );
      await render();
      await screen.findByText(/^Captured/);
      const action = { name: 'Check this result' };
      if (condition_kind === 'planned')
        expect(await screen.findByRole('button', action)).toBeVisible();
      else expect(screen.queryByRole('button', action)).toBeNull();
    }
  );

  it('shows per-treatment values and their eligible counts in capture order', async () => {
    const payload = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ kind: payload.kind }),
        head_materialization: materializationRead({
          payload: {
            ...payload,
            value: null,
            unit_symbol: 'g/L',
            treatments: [
              { level: '0.5', value: 1.2, contributor: payload.contributors[0] },
              { level: '1.5', value: 2.4, contributor: payload.contributors[1] },
            ].map(({ level, value, contributor }) => ({
              levels: [
                { factor_version_id: ids.artifact, factor_name: 'Methanol setpoint', level },
              ],
              value,
              eligible_count: 1,
              run_ids: [contributor.run_id],
            })),
          },
        }),
      })
    );

    await render();
    const headline = await screen.findByRole('region', { name: 'Reported statistic' });
    expect(Array.from(headline.querySelectorAll('dt'), (term) => term.textContent)).toEqual([
      'Methanol setpoint 0.5',
      'Methanol setpoint 1.5',
    ]);
    expect(Array.from(headline.querySelectorAll('dd'), (detail) => detail.textContent)).toEqual([
      '1.2 g/L (n=1)',
      '2.4 g/L (n=1)',
    ]);
  });

  it('shows a choice marker only on the saved table cell that used an override', async () => {
    const payload = ResponseTablePayloadSchema.parse(artifactFixture('response-table-v1'));
    const resultId = payload.matrix.rows[0].cells[0].analysis_result_id!;
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ kind: payload.kind }),
        head_materialization: materializationRead({
          payload,
          choice_evidence: choiceEvidence(resultId),
        }),
      })
    );

    await render();
    const first = await screen.findByRole('row', { name: /Artifact run 0/ });
    const second = screen.getByRole('row', { name: /Artifact run 1/ });
    const marker = within(first).getByText('Non-default choices');
    expect(within(second).queryByText('Non-default choices')).toBeNull();
    await act(async () => marker.focus());
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      /Response time window · Fixture scientist · Response/
    );
    await userEvent.click(screen.getByText('Choices', { selector: 'summary' }));
    expect(screen.getByText('Choices not recorded for 1 value')).toBeVisible();
  });

  it('shows a KPI headline marker and the count for a contributing choice', async () => {
    const payload = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
    read.mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({ kind: payload.kind }),
        head_materialization: materializationRead({
          payload,
          choice_evidence: choiceEvidence(payload.contributors[0].analysis_result_id),
        }),
      })
    );

    await render();
    const headline = await screen.findByRole('region', { name: 'Reported statistic' });
    expect(within(headline).getByText('Non-default choices')).toBeVisible();
    await userEvent.click(screen.getByText('Choices', { selector: 'summary' }));
    const label = await screen.findByText('Response time window');
    expect(label.parentElement).toHaveTextContent(/1 value.*Fixture scientist · Response/);
  });
});
