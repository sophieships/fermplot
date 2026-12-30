import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { chooseOption } from '@/__tests__/select-option';
import { RUN, renderPage, serveRunPage } from '@/features/runs/__tests__/run-detail-page';
import type { Organism } from '@/lib/api/endpoints/organisms';
import type { RunDetail } from '@/lib/api/endpoints/runs';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

const ORGANISMS = '/api/organisms';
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

const page = (organisms: Organism[], total = organisms.length, offset = 0) => ({
  organisms,
  total,
  limit: 200,
  offset,
});

function serve(overrides: Partial<RunDetail> = {}) {
  const api = serveRunPage(runDetailFixture(overrides));
  api.on('get', ORGANISMS, page(ACTIVE));
  api.on('patch', RUN, commandReceipt('run.update', 'run', 'run-1'));
  return api;
}

async function openOrganismDialog() {
  await renderPage('/runs/run-1', { auth: { role: 'scientist' } });
  await userEvent.click(await screen.findByTestId('run-actions-menu'));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Set organism' }));
  await screen.findByRole('dialog', { name: 'Organism' });
}

const organismField = () => screen.getByRole('combobox', { name: 'Organism' });

async function save() {
  await userEvent.click(screen.getByRole('radio', { name: 'Correction' }));
  await userEvent.click(screen.getByRole('button', { name: 'Save' }));
}

describe('set organism from run detail', () => {
  it('reports a failed organism list and reads it again on retry', async () => {
    const api = serve();
    api.on('get', ORGANISMS, inTurn(refusal(500, 'Organisms are offline.'), page(ACTIVE)));
    await openOrganismDialog();

    expect(await screen.findByRole('alert')).toHaveTextContent('Organisms are offline.');
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    await chooseOption(organismField(), 'Escherichia coli', userEvent);
  });

  it('sends the chosen organism and the trimmed strain, then shows them', async () => {
    const api = serve();
    api.on('patch', RUN, () => {
      api.on('get', RUN, runDetailFixture({ organism: ECOLI, strain: 'K-12', data_revision: '1' }));
      return commandReceipt('run.update', 'run', 'run-1');
    });
    await openOrganismDialog();

    await chooseOption(organismField(), 'Escherichia coli', userEvent);
    await userEvent.type(screen.getByLabelText('Strain'), '  K-12  ');
    await save();

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByTestId('run-detail-facts')).toHaveTextContent('Escherichia coli K-12');
    const { pathParams, body, headers } = api.lastRequest('patch', RUN);
    expect(pathParams).toEqual({ run_id: 'run-1' });
    expect(body).toEqual({
      organism_code: 'escherichia_coli',
      strain: 'K-12',
      change_reason: 'correction',
    });
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
  });

  it('sends both fields as null for None and disables the strain', async () => {
    const api = serve({ organism: ECOLI, strain: 'K-12' });
    await openOrganismDialog();

    expect(screen.getByLabelText('Strain')).toHaveValue('K-12');
    await chooseOption(organismField(), 'None', userEvent);
    expect(screen.getByLabelText('Strain')).toBeDisabled();
    await save();

    await waitFor(() =>
      expect(api.lastRequest('patch', RUN).body).toEqual({
        organism_code: null,
        strain: null,
        change_reason: 'correction',
      })
    );
  });

  it('sends an emptied strain as null', async () => {
    const api = serve({ organism: ECOLI, strain: 'K-12' });
    await openOrganismDialog();

    await userEvent.clear(screen.getByLabelText('Strain'));
    await save();

    await waitFor(() =>
      expect(api.lastRequest('patch', RUN).body).toEqual({
        organism_code: 'escherichia_coli',
        strain: null,
        change_reason: 'correction',
      })
    );
  });

  it('offers the run’s inactive organism as its current value', async () => {
    const api = serve({ organism: HUMAN, strain: 'HEK293' });
    await openOrganismDialog();

    expect(organismField()).toHaveTextContent('Homo sapiens');
    await waitFor(() => expect(organismField()).toBeEnabled());
    await userEvent.click(organismField());
    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
      'None',
      'Bacillus subtilis',
      'Escherichia coli',
      'Homo sapiens',
      'Saccharomyces cerevisiae',
    ]);
    await userEvent.click(screen.getByRole('option', { name: 'Homo sapiens' }));
    await userEvent.type(screen.getByLabelText('Strain'), 'T');
    await save();

    await waitFor(() =>
      expect(api.lastRequest('patch', RUN).body).toEqual({
        organism_code: 'homo_sapiens',
        strain: 'HEK293T',
        change_reason: 'correction',
      })
    );
  });

  it('reads every page of the organism list', async () => {
    const more = organism('yarrowia_lipolytica', 'Yarrowia lipolytica', 4952);
    const total = ACTIVE.length + 1;
    const api = serve();
    api.on('get', ORGANISMS, inTurn(page(ACTIVE, total), page([more], total, ACTIVE.length)));
    await openOrganismDialog();

    await waitFor(() => expect(organismField()).toBeEnabled());
    await userEvent.click(organismField());
    expect(await screen.findByRole('option', { name: 'Yarrowia lipolytica' })).toBeInTheDocument();
    expect(api.requestsTo('get', ORGANISMS).map(({ query }) => Object.fromEntries(query))).toEqual([
      { limit: '200', offset: '0' },
      { limit: '200', offset: String(ACTIVE.length) },
    ]);
  });

  it.each([
    [
      'the server refusal',
      refusal(422, {
        code: 'organism_inactive',
        message: 'The organism escherichia_coli is inactive and cannot be newly chosen.',
        organism_code: 'escherichia_coli',
      }),
      'The organism escherichia_coli is inactive and cannot be newly chosen.',
    ],
    [
      'the role a 403 needs',
      refusal(403, { code: 'x' }),
      'Setting the organism needs the scientist role in this workspace.',
    ],
  ])('shows %s and keeps the dialog open', async (_case, reply, shown) => {
    const api = serve();
    api.on('patch', RUN, reply);
    await openOrganismDialog();

    await chooseOption(organismField(), 'Escherichia coli', userEvent);
    await save();

    expect(await screen.findByText(shown)).toBeInTheDocument();
    expect(screen.getByRole('dialog', { name: 'Organism' })).toBeInTheDocument();
  });

  it('is disabled for a viewer, who is told why', async () => {
    const api = serve();
    await renderPage('/runs/run-1', { auth: { role: 'viewer' } });
    await userEvent.click(await screen.findByTestId('run-actions-menu'));

    expect(await screen.findByRole('menuitem', { name: 'Set organism' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
    expect(
      screen.getByText('Setting the organism needs the scientist role in this workspace.')
    ).toBeInTheDocument();
    expect(api.requestsTo('get', ORGANISMS)).toHaveLength(0);
  });
});
