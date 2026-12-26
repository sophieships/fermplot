import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { responseAuthoring } from '@/__tests__/fixtures/response';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderWithProviders } from '@/__tests__/test-utils';
import { analysisChoicesAPI } from '@/lib/api/endpoints/analysis-choices';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import type { EffectsFit, StudyEffectsRead } from '@/lib/api/endpoints/study-results';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { StudyResults } from '../components/study-results';
import { experiment, ids, study } from './study-results-fixtures';

vi.mock(
  '@/lib/api/endpoints/study-results',
  () =>
    ({
      studyResultsAPI: {
        matrix: vi.fn(),
        summary: vi.fn(),
        effects: vi.fn(),
        exportMatrix: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/study-results')>
);
vi.mock(
  '@/lib/api/endpoints/analysis-choices',
  () =>
    ({
      analysisChoicesAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis-choices')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: { list: vi.fn(), jobs: vi.fn() },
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
    can: () => false,
    retains: (capability: string) => capability === 'response_jobs.read',
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'viewer' } },
  }),
}));

const read = () => structuredClone(effectsPayload);

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(studyResultsAPI.matrix).mockResolvedValue(study());
  vi.mocked(studyResultsAPI.effects).mockResolvedValue(read());
  vi.mocked(analysisChoicesAPI.list).mockResolvedValue({
    choices: {
      effects_test_level_and_power: {
        label: 'Effects test level and power',
        kind: 'default',
        settable_at: ['organisation'],
        made_before_results: true,
        affects: ['effects_read'],
        rule: {
          id: 'effects_test_level_and_power',
          version: 1,
          reason: 'Initial convention',
          facts: [],
        },
      },
      effects_model_terms: {
        label: 'Effects model terms',
        kind: 'default',
        settable_at: ['experiment'],
        made_before_results: true,
        affects: ['effects_read'],
        rule: {
          id: 'effects_terms_suggested_from_design',
          version: 3,
          reason: 'Model terms',
          facts: [],
        },
      },
    },
    facts: {},
    labels: { kinds: {}, levels: {}, affects: {}, facts: {} },
    response_authoring: responseAuthoring,
  });
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: { responses: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
});

async function openEffects(effects?: StudyEffectsRead) {
  if (effects) vi.mocked(studyResultsAPI.effects).mockResolvedValue(effects);
  const user = userEvent.setup();
  await renderWithProviders(<StudyResults experiment={experiment} active />);
  await screen.findByRole('row', { name: /Run A/ });
  await user.click(screen.getByRole('tab', { name: 'Effects' }));
  return screen.findByRole('region', { name: 'Effects of Titer' });
}

const row = (region: HTMLElement, name: string) =>
  within(region).getByRole('row', { name: new RegExp(`^${name}\\b`) });

async function selectResponse(name: string) {
  await userEvent.click(screen.getByRole('radio', { name }));
  return screen.getByRole('region', { name: `Effects of ${name}` });
}

describe('Study effects', () => {
  it('lists the plan revision and the origin and value of choices for each response', async () => {
    const panel = await openEffects();
    const user = userEvent.setup();
    await user.click(await within(panel).findByText('Choices'));
    expect(within(panel).getByText('Analysis plan revision 2')).toBeVisible();
    expect(within(panel).getByText('Effects test level and power')).toBeVisible();
    expect(within(panel).getByText('5% test level · 80% power')).toBeVisible();
    expect(within(panel).getByText('Convention v1')).toBeVisible();
    expect(within(panel).getByText('Effects model terms')).toBeVisible();
    expect(within(panel).getByText('Two-factor interactions')).toBeVisible();
    expect(within(panel).getByText('Rule effects_terms_suggested_from_design v3')).toBeVisible();

    const logPanel = await selectResponse('Titer (log)');
    await user.click(within(logPanel).getByText('Choices'));
    expect(within(logPanel).getByText('Convention v1')).toBeVisible();
    expect(analysisChoicesAPI.list).toHaveBeenCalledTimes(1);
  });

  it('shows a refusal when the response has no analysis plan revision', async () => {
    const effects = read();
    const response = effects.responses[0];
    Object.assign(response, {
      outcome: 'refused',
      fit: null,
      analysis_plan_revision: null,
      convention_version: null,
      choices: response.choices.filter((choice) => choice.origin.kind !== 'convention'),
      inputs_digest: null,
      refusal: {
        reason: 'analysis_plan_missing',
        unit_id: null,
        unit_name: null,
        replicate_group: null,
        units: [],
        factors: [],
        levels: [],
      },
    } satisfies Partial<typeof response>);

    const panel = await openEffects(effects);
    expect(within(panel).getByText('This experiment has no analysis plan revision.')).toBeVisible();
    const user = userEvent.setup();
    await user.click(await within(panel).findByText('Choices'));
    expect(within(panel).getByText('Effects model terms')).toBeVisible();
    expect(within(panel).queryByText(/Analysis plan revision/)).toBeNull();
  });

  it('shows an unavailable result when the server adds an outcome', async () => {
    const effects = read();
    Reflect.set(effects.responses[0], 'outcome', 'deferred');
    const panel = await openEffects(effects);
    expect(within(panel).getByText('Effect estimates unavailable.')).toBeInTheDocument();
    expect(within(panel).queryByRole('region', { name: 'Terms for Titer' })).toBeNull();
  });

  it('places the tab between Summary and Jobs', async () => {
    await openEffects();
    expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
      'Matrix',
      'Summary',
      'Effects',
      'Jobs',
    ]);
    expect(studyResultsAPI.effects).toHaveBeenCalledWith(ids.experiment, expect.anything());
  });

  it('reads a fitted response as terms, effects and residual without significance words', async () => {
    const panel = await openEffects();
    const terms = within(panel).getByRole('region', { name: 'Terms for Titer' });
    expect(within(terms).getByRole('columnheader', { name: 'F (Type II)' })).toBeVisible();
    expect(within(terms).getByRole('columnheader', { name: 'Detection' })).toBeVisible();
    expect(within(terms).queryByRole('columnheader', { name: 'Error stratum' })).toBeNull();
    expect(row(terms, 'Block')).toHaveTextContent('4.5451, 110.0564Not detected');
    expect(row(terms, 'Temperature × IPTG')).toHaveTextContent('881, 11< 0.0001Detected');
    expect(row(terms, 'IPTG')).toHaveTextContent('< 0.0001');

    const effects = within(panel).getByRole('region', { name: 'Effects for Titer' });
    expect(within(effects).getByRole('columnheader', { name: 'Difference test' })).toBeVisible();
    expect(row(effects, 'Block')).toHaveTextContent(
      'B2 vs B1-0.25 g/L-0.5081 g/L to 0.008088 g/LNot detected0.2581 g/L0.361 g/L'
    );
    expect(row(effects, 'Temperature')).toHaveTextContent(
      '37 °C vs 30 °C0.375 g/L0.1169 g/L to 0.6331 g/L'
    );
    expect(within(row(effects, 'IPTG')).getByRole('cell', { name: 'Detected' })).toBeVisible();

    expect(panel).toHaveTextContent('Raw scale');
    expect(panel).toHaveTextContent('Runs not in the model: 1 blank, 3 validation');
    expect(panel).toHaveTextContent(
      'Residual standard deviation 0.2345 on 11 df · 16 independent values from 16 runs used'
    );
    expect(panel).toHaveTextContent('Left out for no value: Flask 17');
    expect(panel).toHaveTextContent('No outlier at 5% · largest Flask 15, adjusted p 1.0000');
    expect(screen.getByRole('tabpanel')).not.toHaveTextContent(/significan/i);
  });

  it('labels the coding next to each factor and shows cell levels for categorical factors', async () => {
    const payload = read();
    const fit = payload.responses[0].fit!;
    fit.factor_coding.Temperature = {
      kind: 'numeric',
      center: '33.5',
      half_range: '3.5',
      unit: '°C',
    };
    fit.cells = [{ levels: ['0.1'], units: 8, run: true, estimate: 10, low: 9, high: 11 }];

    const panel = await openEffects(payload);
    const effects = within(panel).getByRole('region', { name: 'Effects for Titer' });
    expect(row(effects, 'Temperature')).toHaveTextContent('numeric');
    expect(row(effects, 'IPTG')).toHaveTextContent('categorical');
    const cells = within(panel).getAllByRole('table', { name: 'Cell means' })[0];
    expect(within(cells).getByRole('columnheader', { name: 'IPTG' })).toBeVisible();
    expect(within(cells).getByRole('cell', { name: '0.1' })).toBeVisible();
  });

  it('reports an effect as not detected without claiming equivalence', async () => {
    const panel = await openEffects();
    const effects = within(panel).getByRole('region', { name: 'Effects for Titer' });
    expect(row(effects, 'Block')).toHaveTextContent('Not detected');
    expect(effects).toHaveTextContent(
      'Equivalence · Not assessed — no equivalence margin declared'
    );
    expect(panel).not.toHaveTextContent(/\bno (difference|effect)\b/i);
  });

  it('names the pointwise comparison and the power from each fitted response', async () => {
    const effects = read();
    Object.assign(effects.responses[1].fit!, {
      model: 'main_effects',
      screening: true,
      test_level: 0.1,
      power: 0.9,
    });
    const panel = await openEffects(effects);
    expect(
      within(panel).getByRole('heading', { name: 'Type II ANOVA · Each term judged alone at 95%' })
    ).toBeVisible();
    expect(
      within(panel).getByRole('columnheader', { name: 'Detection threshold (t × SE)' })
    ).toBeVisible();
    expect(
      within(panel).getByRole('columnheader', {
        name: 'Effect detected 80% of the time, at the noise this experiment measured (estimate)',
      })
    ).toBeVisible();
    const screening = within(await selectResponse('Titer (log)'));
    expect(
      screening.getByRole('heading', { name: 'Type II ANOVA · Each factor judged alone at 90%' })
    ).toBeVisible();
    expect(
      screening.getByRole('columnheader', {
        name: 'Effect detected 90% of the time, at the noise this experiment measured (estimate)',
      })
    ).toBeVisible();
  });

  it('lists omitted interactions and their full and partial aliases', async () => {
    const effects = read();
    const fit = effects.responses[0].fit!;
    fit.model = 'main_effects';
    fit.omitted_interactions = [
      {
        factors: ['Temperature', 'IPTG'],
        aliases: [
          {
            levels: ['37', '0.5'],
            with_factors: ['Feed'],
            with_levels: ['High'],
            correlation: -1,
            kind: 'full',
          },
          {
            levels: ['37', '0.5'],
            with_factors: ['Agitation'],
            with_levels: ['Fast'],
            correlation: 1 / 3,
            kind: 'partial',
          },
        ],
      },
      { factors: ['Temperature', 'Feed'], aliases: [] },
    ];
    const panel = within(await openEffects(effects));

    expect(panel.getByRole('heading', { name: 'Interactions assumed absent' })).toBeVisible();
    expect(panel.getByText(/Fully aliased with Feed \(High\) \(r = -1\)/)).toBeVisible();
    expect(panel.getByText(/Partially aliased with Agitation \(Fast\) \(r = 0\.333/)).toBeVisible();
    expect(panel.getByText('Temperature × Feed')).toBeVisible();
  });

  it('shows every cell mean with its interval and unit count and marks the unrun cell', async () => {
    const effects = read();
    const cell = effects.responses[0].fit!.cells[3];
    Object.assign(cell, { run: false, units: 0 });
    const panel = await openEffects(effects);
    const rows = within(panel).getByRole('table', { name: 'Cell means' });
    expect(
      within(rows)
        .getAllByRole('row')
        .slice(1)
        .map((row) =>
          within(row)
            .getAllByRole('cell')
            .map((cell) => cell.textContent)
        )
    ).toEqual([
      ['30', '0.1', '4.1 g/L', '3.842 g/L to 4.358 g/L', '4'],
      ['30', '0.5', '5 g/L', '4.742 g/L to 5.258 g/L', '4'],
      ['37', '0.1', '3.375 g/L', '3.117 g/L to 3.633 g/L', '4'],
      ['37', '0.5', '6.475 g/L', '6.217 g/L to 6.733 g/L', '0 · Predicted, not run'],
    ]);
  });

  it.each<{ test: EffectsFit['outlier_test']; message: string }>([
    {
      test: {
        kind: 'tested',
        unit_id: 'U15',
        unit_name: 'Flask 15',
        studentized_residual: -5.25,
        df: 10,
        p_value: 0.00037,
        adjusted_p_value: 0.00592,
        significance_level: 0.025,
        flagged: true,
      },
      message: 'Possible outlier at 2.5%: Flask 15 (studentized residual -5.25, adjusted p 0.0059)',
    },
    {
      test: {
        kind: 'tested',
        unit_id: 'U15',
        unit_name: 'Flask 15',
        studentized_residual: -2.04,
        df: 10,
        p_value: 0.068,
        adjusted_p_value: 1,
        significance_level: 0.1,
        flagged: false,
      },
      message: 'No outlier at 10% · largest Flask 15, adjusted p 1.0000',
    },
    {
      test: { kind: 'unavailable', reason: 'insufficient_residual_df' },
      message: 'Outlier test unavailable: fewer than two residual degrees of freedom',
    },
    {
      test: { kind: 'unavailable', reason: 'exact_fit_without_one_unit' },
      message: 'Outlier test unavailable: the other runs fit the model exactly',
    },
  ])('renders $message from the outlier test result', async ({ test, message }) => {
    const effects = read();
    const fit = effects.responses[0].fit;
    if (fit) fit.outlier_test = test;

    expect(await openEffects(effects)).toHaveTextContent(message);
  });

  it.each([
    [2, '15 independent values from 16 runs used'],
    [1, '15 independent values from 15 runs used'],
  ])(
    'counts runs used when a grouped unit has %i contributing values',
    async (valueCount, expected) => {
      const effects = read();
      const responses = effects.responses.map((response) => {
        if (response.outcome !== 'fitted' || response.fit?.scale !== 'raw') return response;
        const [first, second, ...rest] = response.fit.units;
        const grouped = {
          ...first,
          run_ids: [...first.run_ids, ...second.run_ids],
          value_count: valueCount,
        };
        return { ...response, fit: { ...response.fit, units: [grouped, ...rest] } };
      });
      const panel = await openEffects({ ...effects, responses });
      expect(panel).toHaveTextContent(expected);
    }
  );

  it('says which unit lacks a replicate kind and where to declare it', async () => {
    const effects = read();
    const responses = effects.responses.map((response) =>
      response.outcome === 'refused'
        ? {
            ...response,
            refusal: {
              replicate_group: null,
              levels: [],
              reason: 'undeclared_replicates' as const,
              units: [],
              unit_id: 'U09',
              unit_name: 'Flask 9',
              factors: [],
            },
          }
        : response
    );
    await openEffects({ ...effects, responses });
    expect(await selectResponse('Acetate')).toHaveTextContent(
      'Run Flask 9 has no replicate kind, or is Grouped with no replicate group. In Experiment design, Units, set the Replicate kind of its unit to Independent, or to Grouped with a Replicate group.'
    );
  });

  it.each([
    ['two_factor_interactions', 'Try fitting main effects only or add runs'],
    ['full_quadratic', 'Try fitting main effects only or add runs'],
    ['main_effects', 'Add runs that vary them independently.'],
  ])('suggests a remedy for confounding in %s', async (model, advice) => {
    const effects = read();
    const [fitted, , refused] = effects.responses;
    refused.refusal!.reason = 'omitted_factor_confounded';
    refused.choices.push({
      ...fitted.choices[1],
      value: { model, factors: ['Feed', 'IPTG'], interaction: [] },
    });
    await openEffects(effects);
    expect(await selectResponse('Acetate')).toHaveTextContent(
      `excluded factors (Temperature). ${advice}`
    );
  });

  it('names the run, reason, and refresh status of a withheld fit', async () => {
    await openEffects();
    expect(await selectResponse('Acetate')).toHaveTextContent(
      'The design cannot estimate Temperature separately from earlier terms.'
    );
    const withheld = within(await selectResponse('Biomass'));
    expect(withheld.getByRole('heading', { name: 'Fit withheld' })).toBeVisible();
    const run = within(withheld.getByRole('listitem'));
    expect(run.getByRole('link', { name: 'Flask 15' })).toHaveAttribute(
      'href',
      '/runs/00000000-0000-0000-0000-00000000100f'
    );
    expect(run.getByText('Stale: the run data changed')).toBeVisible();
    expect(run.getByText('Recomputing')).toBeVisible();
  });

  it('identifies a numerical refusal of the fit when every run is finite', async () => {
    const effects = read();
    const [, , refused] = effects.responses;
    Object.assign(refused.refusal!, {
      reason: 'non_finite_response',
      unit_id: null,
      unit_name: null,
    });
    await openEffects(effects);
    expect(await selectResponse('Acetate')).toHaveTextContent(
      'The fitted results exceed the supported numeric range.'
    );
  });

  it('shows neutral text for an unfamiliar scale, refusal and withheld reason', async () => {
    const effects = read();
    const [fitted, , refused, withheld] = effects.responses;
    Reflect.set(fitted, 'scale', '__proto__');
    Reflect.set(fitted.fit!, 'scale', '__proto__');
    Reflect.set(refused.refusal!, 'reason', 'constructor');
    Reflect.set(withheld, 'withheld', 'constructor');

    const panel = await openEffects(effects);

    expect(within(panel).getByText('Unknown scale')).toBeInTheDocument();
    expect(within(panel).getByText('Effect estimates unavailable.')).toBeInTheDocument();
    expect(await selectResponse('Acetate')).toHaveTextContent('The fit was refused.');
    expect(await selectResponse('Biomass')).toHaveTextContent('Effect estimates withheld.');
  });

  it('shows a dash for F when the residual is exactly zero', async () => {
    const effects = read();
    const [fitted, ...rest] = effects.responses;
    if (fitted.outcome !== 'fitted' || !fitted.fit)
      throw new Error('the fixture starts with a fit');
    const exact = {
      ...fitted,
      fit: {
        ...fitted.fit,
        terms: fitted.fit.terms.map((term) => ({ ...term, f_statistic: null })),
      },
    };
    const panel = await openEffects({ ...effects, responses: [exact, ...rest] });
    const terms = within(panel).getByRole('region', { name: 'Terms for Titer' });
    expect(row(terms, 'Block')).toHaveTextContent('Block—1, 11');
  });
});
