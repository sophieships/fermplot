import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { chooseOption } from '@/__tests__/select-option';
import { renderPage } from '@/features/runs/__tests__/run-detail-page';
import type { Organism, OrganismListResponse } from '@/lib/api/endpoints/organisms';
import type { RunDetail, RunReceipt, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';

const runId = 'run-a';

const state = vi.hoisted(() => ({
  get: vi.fn<typeof runsAPI.get>(),
  getEvents: vi.fn<typeof runsAPI.getEvents>(),
  update: vi.fn<typeof runsAPI.update>(),
  listOrganisms: vi.fn(),
  listAnalysisRuns: vi.fn(),
  role: 'scientist' as string | undefined,
}));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: state.get,
        getConditional: vi.fn<typeof runsAPI.getConditional>(async (id, _etag, config) => ({
          notModified: false,
          data: await state.get(id, config),
          etag: null,
        })),
        getEvents: state.getEvents,
        update: state.update,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/organisms',
  () =>
    ({
      organismsAPI: { list: state.listOrganisms },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/organisms')>
);
vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: { list: state.listAnalysisRuns },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);

const signedInAs = () => ({ role: state.role });
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const ECOLI = {
  code: 'escherichia_coli',
  scientific_name: 'Escherichia coli',
  ncbi_taxonomy_id: 562,
};
const HUMAN = { code: 'homo_sapiens', scientific_name: 'Homo sapiens', ncbi_taxonomy_id: 9606 };

function organism(code: string, scientificName: string, taxon: number): Organism {
  return {
    code,
    scientific_name: scientificName,
    ncbi_taxonomy_id: taxon,
    is_active: true,
    created_at: '2026-11-27T00:00:00+00:00',
    updated_at: '2026-11-27T00:00:00+00:00',
  };
}

const ACTIVE = [
  organism('bacillus_subtilis', 'Bacillus subtilis', 1423),
  organism(ECOLI.code, ECOLI.scientific_name, ECOLI.ncbi_taxonomy_id),
  organism('saccharomyces_cerevisiae', 'Saccharomyces cerevisiae', 4932),
];

function page(organisms: Organism[], total = organisms.length, offset = 0): OrganismListResponse {
  return { organisms, total, limit: 200, offset };
}

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return runDetailFixture({ id: runId, description: null, ...overrides });
}

function receipt(): RunReceipt {
  return {
    receipt_id: '11111111-1111-4111-8111-111111111111',
    operation: 'run.update',
    idempotency_key: 'ui-test',
    status_code: 200,
    committed_at: '2026-08-17T00:00:00Z',
    result: { kind: 'run', id: runId, data_revision: '1' },
  };
}

async function openOrganismDialog(): Promise<ReturnType<typeof userEvent.setup>> {
  const user = userEvent.setup();
  await user.click(await screen.findByTestId('run-actions-menu'));
  await user.click(await screen.findByRole('menuitem', { name: 'Set organism' }));
  await screen.findByRole('dialog', { name: 'Organism' });
  return user;
}

function organismField(): HTMLElement {
  return screen.getByRole('combobox', { name: 'Organism' });
}

beforeEach(() => {
  state.role = 'scientist';
  state.update.mockReset();
  state.listOrganisms.mockReset();
  state.listOrganisms.mockResolvedValue(page(ACTIVE));
  state.get.mockResolvedValue(run());
  state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
  state.listAnalysisRuns.mockResolvedValue({ analysis_runs: [], total: 0, has_more: false });
});

describe('set organism from run detail', () => {
  it('reports a failed organism list and reads it again on retry', async () => {
    state.listOrganisms.mockRejectedValueOnce(new Error('Organisms are offline.'));
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    expect(await screen.findByRole('alert')).toHaveTextContent('Organisms are offline.');
    await user.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    await chooseOption(organismField(), 'Escherichia coli', user);
  });

  it('sends the chosen organism and the trimmed strain, then shows them', async () => {
    state.update.mockImplementation(async () => {
      state.get.mockResolvedValue(run({ organism: ECOLI, strain: 'K-12', data_revision: '1' }));
      return receipt();
    });
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    await chooseOption(organismField(), 'Escherichia coli', user);
    await user.type(screen.getByLabelText('Strain'), '  K-12  ');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { organism_code: 'escherichia_coli', strain: 'K-12', change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByTestId('run-detail-facts')).toHaveTextContent('Escherichia coli K-12');
  });

  it('sends both fields as null for None and disables the strain', async () => {
    state.get.mockResolvedValue(run({ organism: ECOLI, strain: 'K-12' }));
    state.update.mockResolvedValue(receipt());
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    expect(screen.getByLabelText('Strain')).toHaveValue('K-12');
    await chooseOption(organismField(), 'None', user);
    expect(screen.getByLabelText('Strain')).toBeDisabled();
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { organism_code: null, strain: null, change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
  });

  it('sends an emptied strain as null', async () => {
    state.get.mockResolvedValue(run({ organism: ECOLI, strain: 'K-12' }));
    state.update.mockResolvedValue(receipt());
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    await user.clear(screen.getByLabelText('Strain'));
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { organism_code: 'escherichia_coli', strain: null, change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
  });

  it('offers the run’s inactive organism as its current value', async () => {
    state.get.mockResolvedValue(run({ organism: HUMAN, strain: 'HEK293' }));
    state.update.mockResolvedValue(receipt());
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    expect(organismField()).toHaveTextContent('Homo sapiens');
    await user.click(organismField());
    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
      'None',
      'Bacillus subtilis',
      'Escherichia coli',
      'Homo sapiens',
      'Saccharomyces cerevisiae',
    ]);
    await user.click(screen.getByRole('option', { name: 'Homo sapiens' }));
    await user.clear(screen.getByLabelText('Strain'));
    await user.type(screen.getByLabelText('Strain'), 'HEK293T');
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(state.update).toHaveBeenCalledWith(
        runId,
        { organism_code: 'homo_sapiens', strain: 'HEK293T', change_reason: 'correction' },
        expect.stringMatching(/^ui-/)
      )
    );
  });

  it('reads every page of the organism list', async () => {
    const more = organism('yarrowia_lipolytica', 'Yarrowia lipolytica', 4952);
    state.listOrganisms
      .mockResolvedValueOnce(page(ACTIVE, ACTIVE.length + 1))
      .mockResolvedValueOnce(page([more], ACTIVE.length + 1, ACTIVE.length));
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    await user.click(organismField());
    expect(await screen.findByRole('option', { name: 'Yarrowia lipolytica' })).toBeInTheDocument();
    expect(state.listOrganisms.mock.calls.map(([params]) => params)).toEqual([
      { limit: 200, offset: 0 },
      { limit: 200, offset: ACTIVE.length },
    ]);
  });

  it('shows a refusal in the dialog and keeps it open', async () => {
    state.update.mockRejectedValue(
      new APIError(422, 'Unprocessable', {
        detail: {
          code: 'organism_inactive',
          message: 'The organism escherichia_coli is inactive and cannot be newly chosen.',
          organism_code: 'escherichia_coli',
        },
      })
    );
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    await chooseOption(organismField(), 'Escherichia coli', user);
    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText(
        'The organism escherichia_coli is inactive and cannot be newly chosen.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'Organism' })).toBeInTheDocument();
  });

  it('explains a 403', async () => {
    state.update.mockRejectedValue(new APIError(403, 'Forbidden', { detail: { code: 'x' } }));
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = await openOrganismDialog();

    await user.click(screen.getByRole('radio', { name: 'Correction' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(
      await screen.findByText('Setting the organism needs the scientist role in this workspace.')
    ).toBeInTheDocument();
  });

  it('is disabled for a viewer, who is told why', async () => {
    state.role = 'viewer';
    await renderPage(`/runs/${runId}`, { auth: signedInAs });
    const user = userEvent.setup();
    await user.click(await screen.findByTestId('run-actions-menu'));

    expect(await screen.findByRole('menuitem', { name: 'Set organism' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(
      screen.getByText('Setting the organism needs the scientist role in this workspace.')
    ).toBeInTheDocument();
    expect(state.listOrganisms).not.toHaveBeenCalled();
  });
});
