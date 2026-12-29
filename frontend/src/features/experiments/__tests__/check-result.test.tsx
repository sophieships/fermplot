import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { materializationRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { kpiMaterialization } from '@/__tests__/fixtures/board-test-fixtures';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { ResultReview } from '@/lib/api/endpoints/artifacts';
import { KpiPayloadSchema } from '@/lib/validation/artifacts.schema';
import { CheckResult } from '../components/check-result';
import ResultComparison from '../components/result-comparison';
import { ids } from './study-results-fixtures';

const signedInAs = { workspaceId: 'w' } as const;
const REVIEW = '/api/artifacts/review';

function draftReview(): ResultReview {
  const kpi = KpiPayloadSchema.parse(artifactFixture('kpi-v1'));
  return {
    experiment_id: ids.experiment,
    experiment_name: 'Dose study',
    response_id: ids.response,
    response_label: 'Peak',
    note: {
      factor_version_ids: [ids.factorVersion],
      question: 'Which level?',
      intent: 'exploratory',
      narrative: [
        '<strong>A wins</strong>',
        { request: 'means', field: 'value', levels: ['A'] },
        { request: 'means', field: 'value', levels: ['missing'] },
      ],
    },
    changes: [],
    original: [ids.run],
    outside: { [ids.secondRun]: 'Second run' },
    missing: [],
    whole_current: false,
    condition_kind: 'planned',
    runs: [],
    kpi: {
      ...kpi,
      unit_symbol: 'g/L',
      statistic: 'mean',
      treatments: [
        {
          levels: [{ factor_version_id: ids.factorVersion, factor_name: 'Dose', level: 'A' }],
          value: 9,
          eligible_count: 1,
          run_ids: [ids.run],
        },
      ],
    },
    effects: null,
    effects_factor_version_ids: {},
  };
}

it('keeps author prose separate from native values and only widens the selection on request', async () => {
  const user = userEvent.setup();
  const review = draftReview();
  stubApiFetch().on(
    'post',
    REVIEW,
    inTurn<ResultReview>(review, {
      ...review,
      whole_current: true,
      effects: effectsPayload.responses[0],
    })
  );
  await renderWithProviders(<CheckResult experimentId={ids.experiment} />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'Open analysis draft' }));
  const file = new File(['{}'], 'draft.json', { type: 'application/json' });
  await user.upload(screen.getByLabelText(/Analysis draft/), file);
  expect(await screen.findByText('<strong>A wins</strong>')).toBeInTheDocument();
  expect(screen.getByText(/A · Value · 9 g\/L/)).toBeInTheDocument();
  expect(screen.getByText(/missing · Value · Unresolved/)).toBeInTheDocument();
  expect(screen.getByText(/Effects requires all current home runs/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Preview whole current study' }));
  const current = await screen.findByRole('table', { name: 'Current · Whole study' });
  expect(within(current).getAllByText('Effects').length).toBeGreaterThan(0);
  expect(screen.getByText(/A · Value · Unresolved/)).toBeInTheDocument();
  const panel = { name: `Effects of ${effectsPayload.responses[0].label}` };
  expect(screen.queryByRole('region', panel)).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Model, exclusions and analysis choices' }));
  expect(await screen.findByRole('region', panel)).toBeVisible();
});

it('offers a whole-study preview only when planned conditions are available there', async () => {
  const user = userEvent.setup();
  const refused = (can_preview_whole: boolean, message: string) =>
    refusal(409, { code: 'review_conditions_unsupported', can_preview_whole, message });
  const api = stubApiFetch();
  api.on(
    'post',
    REVIEW,
    inTurn<ResultReview>(
      refused(false, 'No planned conditions.'),
      refused(true, 'Only the whole study has planned conditions.'),
      refused(false, 'The plan changed.')
    )
  );
  const saved = kpiMaterialization();
  await renderWithProviders(<CheckResult saved={saved} />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'Check this result' }));
  expect(await screen.findByText('No planned conditions.')).toBeInTheDocument();
  const preview = { name: 'Preview whole current study' };
  expect(screen.queryByRole('button', preview)).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  await user.click(await screen.findByRole('button', preview));
  expect(await screen.findByText('The plan changed.')).toBeVisible();
  expect(api.lastRequest('post', REVIEW).body).toEqual({
    materialization_id: saved.id,
    whole_current: true,
  });
});

const versions: Record<string, string> = {
  Temperature: ids.factorVersion,
  IPTG: '54555556-1111-4222-8333-444444444444',
};

function comparison(reversed: boolean, value: number, current = versions) {
  const review = draftReview();
  const response = effectsPayload.responses[0];
  const fit = response.fit;
  if (!fit) throw new Error('Expected a fitted response');
  const factors = Object.keys(current);
  if (reversed) factors.reverse();
  const levels = reversed ? ['B', 'A'] : ['A', 'B'];
  const treatments = [levels, [...levels].reverse()].map((pair, index) => ({
    levels: factors.map((factor_name, i) => ({
      factor_name,
      factor_version_id: current[factor_name],
      level: pair[i],
    })),
    eligible_count: 1,
    run_ids: [index ? ids.secondRun : ids.run],
    value: index ? 30 : value,
  }));
  return {
    ...review,
    note: {
      question: 'Temperature=A, IPTG=B',
      intent: 'exploratory',
      factor_version_ids: Object.values(versions),
      narrative: [
        { request: 'means', field: 'value', levels: ['A', 'B'] },
        { request: 'effects', field: 'estimate', levels: ['A', 'B'] },
      ],
    },
    kpi: {
      ...KpiPayloadSchema.parse(artifactFixture('kpi-v1')),
      statistic: 'mean',
      unit_symbol: 'g/L',
      treatments,
    },
    effects_factor_version_ids: current,
    effects: {
      ...response,
      choices: [],
      fit: {
        ...fit,
        factors,
        cells: treatments.map((row) => ({
          ...fit.cells[0],
          levels: row.levels.map((item) => item.level),
          estimate: row.value,
        })),
      },
    },
  } satisfies ResultReview;
}

it('keeps both citations on the original factor versions after a swap', async () => {
  const review = comparison(true, 10);
  const show = (data: ResultReview) => <ResultComparison review={data} switchScope={vi.fn()} />;
  const { rerender } = await renderWithProviders(show(review), { auth: signedInAs });
  expect(
    screen.getAllByText(/^Current (run summary|Effects) ·/).map((el) => el.textContent)
  ).toEqual([
    'Current run summary · A / B · Value · 10 g/L',
    'Current Effects · A / B · Estimate · 10 g/L',
  ]);
  for (const factor_version_ids of [[], [ids.factor, versions.IPTG]]) {
    rerender(show({ ...review, note: { ...review.note, factor_version_ids } }));
    expect(screen.getAllByText(/· Unresolved/)).toHaveLength(2);
  }
});

function savedEffects(effects: ReturnType<typeof comparison>['effects']) {
  return materializationRead({
    input_manifest: {
      ...materializationRead().input_manifest,
      selection: { effects_factor_version_ids: versions },
    },
    payload: {
      kind: 'effects:v1',
      schema_version: 1,
      capture_id: ids.manifest,
      cause: 'artifact',
      analysis_plan_revision: effects.analysis_plan_revision,
      convention_version: effects.convention_version,
      model_version: effectsPayload.model_version,
      inputs_digest: effects.inputs_digest,
      response: effects,
    },
  });
}

it('prints saved and current cell means inside their intervals and marks a printed change', async () => {
  const fitted = (estimate: number) => {
    const review = comparison(false, 10);
    const [cell] = review.effects.fit.cells;
    review.effects.fit.cells = [{ ...cell, estimate, low: 10.0001, high: 10.0003 }];
    return review;
  };
  const show = (estimate: number) => (
    <ResultComparison
      saved={savedEffects(fitted(10.0002).effects)}
      review={fitted(estimate)}
      switchScope={vi.fn()}
    />
  );
  const { rerender } = await renderWithProviders(show(10.00028), { auth: signedInAs });
  const [saved, current] = screen.getAllByRole('table');
  expect(within(saved).getByText('10.0002 g/L')).toBeVisible();
  expect(within(saved).getAllByText('95% · 10.0001 to 10.0003')).toHaveLength(2);
  expect(within(current).getByText('10.00028 g/L')).toBeVisible();
  expect(screen.getByText(/· Estimate · 10\.00028 g\/L$/)).toBeVisible();
  expect(screen.getByText('Result value changed')).toBeVisible();
  rerender(show(10.0002));
  expect(screen.queryByText('Result value changed')).toBeNull();
});

it('identifies changed fitted units only when both fits show their membership', async () => {
  const review = comparison(false, 10);
  const { effects } = review;
  const [first, second] = effects.fit.units;
  const pair = [ids.run, ids.secondRun];
  const saved = savedEffects({
    ...effects,
    fit: { ...effects.fit, units: [{ ...first, run_ids: pair, value_count: 2 }] },
  });
  const runs = pair.map((run_id, index) => ({
    run_id,
    name: index ? 'Beta' : 'Alpha',
    replicate: 'independent',
    group: null,
    draft_declaration: null,
    block: null,
    role: null,
    exclusion: null,
    freshness: 'current',
    reasons: [],
    original_analysis_run_id: null,
    analysis_run_id: null,
    analysis_result_id: null,
    input_manifest_id: null,
    changes: [],
  }));
  const show = (units: typeof effects.fit.units) => (
    <ResultComparison
      saved={saved}
      review={{
        ...review,
        runs,
        note: null,
        effects: { ...effects, fit: { ...effects.fit, units } },
      }}
      switchScope={vi.fn()}
    />
  );
  const { rerender } = await renderWithProviders(
    show([
      { ...first, run_ids: [ids.run] },
      { ...second, run_ids: [ids.secondRun] },
    ]),
    { auth: signedInAs }
  );
  expect(screen.getAllByText(/Fitted unit changed · Saved with Alpha, Beta/)).toHaveLength(2);
  rerender(show([{ ...first, run_ids: [...pair].reverse() }]));
  expect(screen.queryByText(/Fitted unit changed/)).toBeNull();
  rerender(show([]));
  expect(screen.queryByText(/Fitted unit changed/)).toBeNull();
});

it('compares saved values across a swap only at matching levels and numeric centers', async () => {
  function mixed(reversed: boolean, value: number, current = versions, center = '1', unit = '°C') {
    const review = comparison(reversed, value, current);
    const { fit } = review.effects;
    fit.factor_coding = {
      ...fit.factor_coding,
      Temperature: { kind: 'numeric', center, half_range: '1', unit },
    };
    for (const cell of fit.cells) cell.levels = [cell.levels[fit.factors.indexOf('IPTG')]];
    return review;
  }
  const { kpi, effects } = mixed(false, 10);
  const saved = [materializationRead({ payload: kpi }), savedEffects(effects)];
  const show = (value: number, current = versions, center = '1', unit = '°C') => {
    const review = mixed(true, value, current, center, unit);
    return (
      <>
        {saved.map((item, index) => (
          <ResultComparison
            key={index}
            review={{ ...review, note: null }}
            saved={item}
            switchScope={vi.fn()}
          />
        ))}
      </>
    );
  };
  const { rerender } = await renderWithProviders(show(10.000000000000007), { auth: signedInAs });
  expect(screen.queryByText('Result value changed')).toBeNull();
  rerender(show(12, { ...versions, Temperature: ids.factor }));
  expect(screen.queryByText('Result value changed')).toBeNull();
  rerender(show(12, versions, '2'));
  expect(screen.getAllByText('Result value changed')).toHaveLength(1);
  rerender(show(12, versions, '1', 'K'));
  expect(screen.getAllByText('Result value changed')).toHaveLength(1);
  rerender(show(12, versions, '1.0'));
  expect(screen.getAllByText('Result value changed')).toHaveLength(2);
});
