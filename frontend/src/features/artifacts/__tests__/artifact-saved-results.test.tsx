import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture, flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  artifactRead,
  freshness,
  ids,
  materializationRead,
  versionedDetail,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { responseAuthoring } from '@/__tests__/fixtures/response';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { Theme } from '@/components/theme-provider';
import type { ArtifactChoiceEvidence, ArtifactDetail } from '@/lib/api/endpoints/artifacts';
import { KpiPayloadSchema, ResponseTablePayloadSchema } from '@/lib/validation/artifacts.schema';
import ArtifactDetailView from '../artifact-detail-view';
import { ARTIFACT, forArtifact, REQUESTS, requestPage, versioned } from './artifact-api-stub';

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

let api: ApiFetchStub;

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
  api.on('get', REQUESTS, forArtifact(requestPage()));
});

function render(saved: Partial<ArtifactDetail>, initialTheme?: Theme) {
  api.on('get', ARTIFACT, forArtifact(versioned(versionedDetail(saved))));
  return renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />, {
    auth: { role: 'viewer' },
    initialTheme,
    url: `/artifacts/${ids.artifact}`,
  });
}

function choiceEvidence(resultId: string): ArtifactChoiceEvidence {
  api.on('get', '/api/analysis-choices', {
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
      await render({
        artifact: artifactRead({ kind: payload.kind }),
        head_materialization: saved,
      });
      await screen.findByText(/^Captured/);
      const action = { name: 'Check this result' };
      if (condition_kind === 'planned')
        expect(await screen.findByRole('button', action)).toBeVisible();
      else expect(screen.queryByRole('button', action)).toBeNull();
    }
  );

  it('shows per-treatment values and their eligible counts in capture order', async () => {
    const payload = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
    await render({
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
            levels: [{ factor_version_id: ids.artifact, factor_name: 'Methanol setpoint', level }],
            value,
            eligible_count: 1,
            run_ids: [contributor.run_id],
          })),
        },
      }),
    });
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
    await render({
      artifact: artifactRead({ kind: payload.kind }),
      head_materialization: materializationRead({
        payload,
        choice_evidence: choiceEvidence(resultId),
      }),
    });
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
    await render({
      artifact: artifactRead({ kind: payload.kind }),
      head_materialization: materializationRead({
        payload,
        choice_evidence: choiceEvidence(payload.contributors[0].analysis_result_id),
      }),
    });
    const headline = await screen.findByRole('region', { name: 'Reported statistic' });
    expect(within(headline).getByText('Non-default choices')).toBeVisible();
    await userEvent.click(screen.getByText('Choices', { selector: 'summary' }));
    const label = await screen.findByText('Response time window');
    expect(label.parentElement).toHaveTextContent(/1 value.*Fixture scientist · Response/);
  });
});

const catalogueChanged = {
  artifact: artifactRead({
    freshness: freshness({ data_state: 'stale', reasons: ['catalogue_changed'] }),
  }),
};

describe('artifact detail layout', () => {
  it('keeps the evidence, its numbers and its provenance reachable', async () => {
    await render(catalogueChanged);

    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('row').length).toBeGreaterThan(1);
    expect(screen.getByRole('region', { name: 'Provenance' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Results' })).toBeInTheDocument();
  });

  it.each(['light', 'dark'] as const)(
    'states every status in words and a glyph, never in colour alone, in the %s theme',
    async (initialTheme) => {
      await render(
        {
          ...catalogueChanged,
          head_materialization: materializationRead({ payload: flaggedSeriesFixture() }),
        },
        initialTheme
      );
      await screen.findByTestId('chart');

      expect(screen.getByTitle('Data changed: the unit catalog changed')).toHaveTextContent(
        'Data changed'
      );
      const table = within(screen.getByRole('table'));
      const qualityCell = table.getAllByText('Suspect')[0];
      expect(qualityCell).toBeInTheDocument();
      expect(qualityCell.parentElement?.textContent).toContain('!');
      expect(table.queryByText('Good')).not.toBeInTheDocument();
    }
  );
});
