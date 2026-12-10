import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { runDetailFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { failFirstRead, renderWithProviders as render } from '@/__tests__/test-utils';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { DryWeightFactorsResponse } from '@/lib/api/endpoints/organisms';
import type { DeclaredCalibration } from '@/lib/api/endpoints/run-calibrations';
import type { RunDetail } from '@/lib/api/endpoints/runs';
import { RunActionsMenu } from '../components/run-actions-menu';
import { RunCalibrationsDialog } from '../components/run-calibrations-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

const calibration: DeclaredCalibration = {
  id: 'calibration-1',
  metric: { id: 'id-od_600', code: 'od_600', name: 'OD 600' },
  g_per_l_per_unit: 0.35,
  note: 'Lab curve',
  actor_name: 'Scientist',
  declared_at: '2026-12-02T09:00:00Z',
};

const corynebacterium = {
  code: 'corynebacterium_glutamicum',
  scientific_name: 'Corynebacterium glutamicum',
  ncbi_taxonomy_id: 1718,
};
const publishedFactor = {
  factor_min_g_per_l_per_od: 0.23,
  factor_max_g_per_l_per_od: 0.27,
  strain: 'Itaconic acid producing strains',
  wavelength_nm: 600,
  instrument: 'Photometer',
  path_length: null,
  growth_conditions: null,
  authors: 'Schmollack M, et al.',
  year: 2022,
  title: 'Corynebacterium glutamicum produces itaconic acid',
  journal: 'Biotechnology for Biofuels and Bioproducts',
  doi: '10.1186/s13068-022-02238-3',
  url: null,
  locator: 'Methods (PMC9753420)',
};
const publishedFactors: DryWeightFactorsResponse = {
  organism_code: corynebacterium.code,
  range_600_nm: {
    factor_min_g_per_l_per_od: 0.23,
    factor_max_g_per_l_per_od: 0.353,
    count: 2,
  },
  rows: [
    publishedFactor,
    {
      ...publishedFactor,
      factor_min_g_per_l_per_od: 0.353,
      factor_max_g_per_l_per_od: 0.353,
      strain: 'AROM3',
      instrument: 'V-1200 spectrophotometer',
      authors: 'Poethe S-S, et al.',
      year: 2024,
      title: 'Growth experiments with Corynebacterium glutamicum',
      journal: 'Applied Microbiology and Biotechnology',
      doi: '10.1007/s00253-024-13319-8',
      locator: 'Materials and methods, growth experiments (PMC11525245)',
    },
  ],
};

function serve(initial: DeclaredCalibration[] = [], reference = publishedFactors) {
  const server = { calibrations: initial };
  const write = vi.fn<(path: string, init: RequestInit) => Response | Promise<Response>>();
  const requests = vi.fn<typeof fetch>(async (input, init) => {
    const url = new URL(String(input));
    if (init?.method && init.method !== 'GET') return write(url.pathname, init);
    if (url.pathname === '/api/runs/run-1/calibrations') return jsonResponse(server);
    if (url.pathname === '/api/organisms/corynebacterium_glutamicum/dry-weight-factors') {
      return jsonResponse(reference);
    }
    if (url.pathname === '/api/runs' && url.searchParams.get('experiment_id') === 'study-1') {
      return jsonResponse({
        runs: [
          runListItemFixture({ id: 'run-1', name: 'Run A' }),
          runListItemFixture({ id: 'run-2', name: 'Run B' }),
          runListItemFixture({ id: 'run-3', name: 'Run C', data_revision: '4' }),
        ],
        total: 3,
        limit: 200,
        offset: 0,
      });
    }
    if (url.pathname === '/api/metrics') {
      return jsonResponse({
        metrics: [
          metricFixture('od_600', 'OD 600', {
            quantity_kind: 'optical_density',
            default_unit_id: 'au',
          }),
          metricFixture('dry_cell_weight', 'Dry cell weight', { quantity_kind: 'concentration' }),
        ],
        total: 2,
      });
    }
    if (url.pathname === '/api/units') {
      return jsonResponse([
        unitFixture({
          id: 'au',
          symbol: 'AU',
          name: 'Absorbance unit',
          unit_type: 'signal',
          base_unit_id: null,
        }),
      ]);
    }
    throw new Error(`Unexpected GET ${url}`);
  });
  vi.stubGlobal('fetch', requests);
  return { requests, write, server };
}

function receipt(id: string, revision: string, operation = 'run.calibration.declare') {
  return jsonResponse({
    receipt_id: 'receipt',
    operation,
    idempotency_key: 'key',
    status_code: 200,
    committed_at: '2026-12-02T09:30:00Z',
    result: { kind: 'run', id, data_revision: revision },
  });
}

async function openForm(
  experimentId: string | null = null,
  organism: RunDetail['organism'] = null
) {
  const user = userEvent.setup();
  await render(
    <RunCalibrationsDialog
      run={runDetailFixture({ experiment_id: experimentId, organism })}
      open
      onOpenChange={vi.fn()}
    />
  );
  await user.click(await screen.findByRole('button', { name: 'Declare calibration' }));
  await waitFor(() => expect(screen.getByLabelText(/^Metric/)).toBeEnabled());
  return user;
}

describe('Calibrations on the run page', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('reports a failed calibrations read and reads again on retry', async () => {
    const { requests } = serve([calibration]);
    failFirstRead(requests, '/api/runs/run-1/calibrations', 'Calibrations are offline.');
    await render(<RunCalibrationsDialog run={runDetailFixture()} open onOpenChange={vi.fn()} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Calibrations are offline.');
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('Lab curve')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('reports a failed metric catalogue in the form and reads it again on retry', async () => {
    const { requests } = serve();
    failFirstRead(requests, '/api/metrics', 'Metrics are offline.');
    const user = userEvent.setup();
    await render(<RunCalibrationsDialog run={runDetailFixture()} open onOpenChange={vi.fn()} />);
    await user.click(await screen.findByRole('button', { name: 'Declare calibration' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Metrics are offline.');
    await user.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.getByLabelText(/^Metric/)).toBeEnabled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('offers optical density metrics and excludes dry weight', async () => {
    serve();
    const user = await openForm();

    await user.click(screen.getByLabelText(/^Metric/));

    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
      'OD 600',
    ]);
    expect(screen.queryByRole('group', { name: 'Also apply to' })).not.toBeInTheDocument();
  });

  it('previews a positive factor and requires it to submit', async () => {
    serve();
    const user = await openForm();
    await chooseOption(screen.getByLabelText(/^Metric/), 'OD 600', user);
    await user.type(screen.getByLabelText(/^Note/), 'Lab curve');
    const factor = await screen.findByLabelText(/^g\/L per AU/);
    const submit = screen.getByRole('button', { name: 'Save calibration' });

    expect(factor).toHaveValue('');
    expect(submit).toBeDisabled();
    await user.type(factor, '0.35');
    expect(screen.getByText('OD 10 is 3.5 g/L of dry weight.')).toBeVisible();
    expect(submit).toBeEnabled();

    await user.clear(factor);
    expect(screen.queryByText(/g\/L of dry weight/)).not.toBeInTheDocument();
    expect(submit).toBeDisabled();
    await user.type(factor, '0');
    expect(screen.queryByText(/g\/L of dry weight/)).not.toBeInTheDocument();
    expect(submit).toBeDisabled();
  });

  it('shows the published range for the run organism and opens the citations', async () => {
    serve();
    const user = await openForm(null, corynebacterium);
    const hint = await screen.findByText(/^Published at 600 nm/);
    expect(hint).toHaveTextContent(
      'Published at 600 nm: 0.23–0.353 g/L per unit for Corynebacterium glutamicum (2 sources)'
    );
    expect(screen.getByLabelText(/^g\/L per AU/)).toHaveValue('');

    const citation = screen.getByText('Methods (PMC9753420)');
    expect(citation).not.toBeVisible();
    await user.click(screen.getByText('Sources'));

    expect(citation).toBeVisible();
    expect(screen.getByText('0.23–0.27 g/L')).toBeVisible();
    expect(screen.getByText('Itaconic acid producing strains · 600 nm · Photometer')).toBeVisible();
    expect(screen.getByRole('link', { name: '10.1186/s13068-022-02238-3' })).toHaveAttribute(
      'href',
      'https://doi.org/10.1186/s13068-022-02238-3'
    );
  });

  it('shows no published hint for a run without an organism', async () => {
    const { requests } = serve();
    await openForm();

    expect(screen.queryByText(/^Published at 600 nm/)).not.toBeInTheDocument();
    expect(screen.queryByText('Sources')).not.toBeInTheDocument();
    expect(requests).not.toHaveBeenCalledWith(
      expect.stringContaining('/dry-weight-factors'),
      expect.anything()
    );
  });

  it('shows no published hint when the reference has no 600 nm range', async () => {
    const { requests } = serve([], { ...publishedFactors, range_600_nm: null, rows: [] });
    await openForm(null, corynebacterium);

    await waitFor(() =>
      expect(requests).toHaveBeenCalledWith(
        expect.stringContaining('/dry-weight-factors'),
        expect.anything()
      )
    );
    expect(screen.queryByText(/^Published at 600 nm/)).not.toBeInTheDocument();
    expect(screen.queryByText('Sources')).not.toBeInTheDocument();
  });

  it('writes selected study runs in sequence and shows each outcome after a refusal', async () => {
    const { write } = serve();
    const first = Promise.withResolvers<Response>();
    write
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(
        jsonResponse(
          {
            detail: { code: 'calibration_invalid', field: 'note', message: 'State the source.' },
          },
          { status: 422 }
        )
      )
      .mockReturnValueOnce(receipt('run-3', '4'));
    const user = await openForm('study-1');
    await chooseOption(screen.getByLabelText(/^Metric/), 'OD 600', user);
    await user.type(await screen.findByLabelText(/^g\/L per AU/), '0.35');
    await user.type(screen.getByLabelText(/^Note/), ' Lab curve ');
    await user.click(await screen.findByRole('checkbox', { name: 'Run B' }));
    await user.click(screen.getByRole('checkbox', { name: 'Run C' }));
    expect(screen.queryByRole('checkbox', { name: 'Run A' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Save calibration' }));

    expect(write).toHaveBeenCalledTimes(1);
    first.resolve(receipt('run-1', '1'));
    const outcome = await screen.findByText('Unchanged', { exact: false });
    expect(outcome).toHaveTextContent('Run C · Unchanged');
    expect(screen.getByText('Declared', { exact: false })).toHaveTextContent('Run A · Declared');
    expect(screen.getByText('Refused. State the source.', { exact: false })).toHaveTextContent(
      'Run B · Refused. State the source.'
    );
    expect(
      write.mock.calls.map(([path, init]) => [path, init.method, JSON.parse(String(init.body))])
    ).toEqual([
      [
        '/api/runs/run-1/calibrations/id-od_600',
        'PUT',
        { g_per_l_per_unit: 0.35, note: ' Lab curve ' },
      ],
      [
        '/api/runs/run-2/calibrations/id-od_600',
        'PUT',
        { g_per_l_per_unit: 0.35, note: ' Lab curve ' },
      ],
      [
        '/api/runs/run-3/calibrations/id-od_600',
        'PUT',
        { g_per_l_per_unit: 0.35, note: ' Lab curve ' },
      ],
    ]);
    const keys = write.mock.calls.map(([, init]) =>
      new Headers(init.headers).get('Idempotency-Key')
    );
    keys.forEach((key) => expect(key).toMatch(/^ui-/));
    expect(new Set(keys).size).toBe(3);
  });

  it('opens from the run menu and removes a calibration after confirmation', async () => {
    const { requests, server, write } = serve([calibration]);
    write.mockImplementation(() => {
      server.calibrations = [];
      return receipt('run-1', '1', 'run.calibration.remove');
    });
    const user = userEvent.setup();
    await render(
      <RunActionsMenu run={runDetailFixture()} workspaceRole="scientist" onArchived={vi.fn()} />
    );
    await user.click(screen.getByRole('button', { name: 'More run actions' }));
    await user.click(screen.getByRole('menuitem', { name: 'Calibrations' }));

    expect(await screen.findByText('Lab curve')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Remove OD 600 calibration' }));
    expect(write).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Remove calibration' }));

    expect(await screen.findByRole('heading', { name: 'Calibrations' })).toBeVisible();
    expect(screen.queryByText('Lab curve')).not.toBeInTheDocument();
    expect(write).toHaveBeenCalledExactlyOnceWith(
      '/api/runs/run-1/calibrations/id-od_600',
      expect.objectContaining({ method: 'DELETE' })
    );
    expect(new Headers(write.mock.calls[0][1].headers).get('Idempotency-Key')).toMatch(/^ui-/);
    expect(
      requests.mock.calls.filter(
        ([input, init]) =>
          new URL(String(input)).pathname === '/api/runs/run-1/calibrations' &&
          init?.method === 'GET'
      )
    ).toHaveLength(2);
  });

  it('disables calibrations for viewers and explains the required role', async () => {
    const { requests } = serve();
    const user = userEvent.setup();
    await render(
      <RunActionsMenu run={runDetailFixture()} workspaceRole="viewer" onArchived={vi.fn()} />
    );

    await user.click(screen.getByRole('button', { name: 'More run actions' }));

    expect(screen.getByRole('menuitem', { name: 'Calibrations' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(
      screen.getByText('Editing calibrations needs the scientist role in this workspace.')
    ).toBeVisible();
    expect(requests).not.toHaveBeenCalled();
  });
});
