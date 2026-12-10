import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { failFirstRead, renderWithProviders as render } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { DeclaredSolution } from '@/lib/api/endpoints/run-solutions';
import { RunSolutionsDialog } from '../components/run-solutions-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

const destination = '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions';
const source = '/api/runs/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/solutions';
const fetchRequests = vi.fn<typeof fetch>();

function solution(id: string, declaration: DeclaredSolution['declaration']): DeclaredSolution {
  return {
    id,
    declaration,
    channel: null,
    holds: null,
    not_built: null,
    additions: [],
    actor_name: 'Scientist',
    declared_at: '2026-12-02T09:00:00Z',
  };
}

const stock = solution('cccccccc-cccc-4ccc-8ccc-cccccccccccc', {
  name: 'Glucose stock',
  lines: [{ kind: 'species', species: 'glucose', value: 200, unit: 'g/L' }],
});
const medium = solution('dddddddd-dddd-4ddd-8ddd-dddddddddddd', {
  name: 'Basal medium',
  lines: [{ kind: 'solution', solution_id: stock.id, value: 20, unit: 'mL/L' }],
});

function requests() {
  return fetchRequests.mock.calls.map(([input, init]) => ({
    path: new URL(String(input)).pathname,
    method: init?.method ?? 'GET',
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
  }));
}

function writes() {
  return requests().filter(({ method }) => method !== 'GET');
}

function serve(recipes: DeclaredSolution[], existing: DeclaredSolution[]) {
  let declarations = 0;
  const receiptIds = [
    'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    'ffffffff-ffff-4fff-8fff-ffffffffffff',
  ];
  fetchRequests.mockImplementation(async (input, init) => {
    const url = new URL(String(input));
    const method = init?.method ?? 'GET';
    if (method === 'GET' && url.pathname === '/api/runs') {
      const runs = [
        runListItemFixture({ id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', name: 'Current run' }),
        runListItemFixture({ id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', name: 'Previous run' }),
      ].filter(({ name }) => name.includes(url.searchParams.get('search') ?? ''));
      return jsonResponse({ runs, total: runs.length, limit: 50, offset: 0 });
    }
    if (method === 'GET' && url.pathname === '/api/metrics')
      return jsonResponse({
        metrics: [metricFixture('bottle', 'Bottle weight', { quantity_kind: 'bottle_mass' })],
        total: 1,
      });
    if (method === 'GET' && url.pathname === source)
      return jsonResponse({ run_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', solutions: recipes });
    if (method === 'GET' && url.pathname === destination)
      return jsonResponse({ run_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', solutions: existing });
    if (method === 'POST' && url.pathname === destination) {
      const id = receiptIds[declarations++];
      return jsonResponse(
        {
          receipt_id: id,
          idempotency_key: new Headers(init?.headers).get('Idempotency-Key'),
          operation: 'run.solution.declare',
          status_code: 201,
          committed_at: '2026-12-02T09:30:00Z',
          result: { kind: 'run_solution', id, data_revision: String(declarations) },
        },
        { status: 201 }
      );
    }
    throw new Error(`Unexpected ${method} ${url.pathname}`);
  });
}

async function review({
  recipes = [medium, stock],
  existing = [],
  selected,
}: {
  recipes?: DeclaredSolution[];
  existing?: DeclaredSolution[];
  selected: string[];
}) {
  serve(recipes, existing);
  const user = userEvent.setup();
  await render(
    <RunSolutionsDialog runId="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" open onOpenChange={vi.fn()} />
  );
  await user.click(await screen.findByRole('button', { name: 'Copy from another run' }));
  await screen.findByRole('option', { name: 'Previous run' });
  expect(screen.queryByRole('option', { name: 'Current run' })).toBeNull();
  await user.type(screen.getByRole('combobox', { name: 'Search source runs' }), 'Previous');
  await user.click(await screen.findByRole('option', { name: 'Previous run' }));
  for (const name of selected) await user.click(await screen.findByRole('checkbox', { name }));
  await user.click(screen.getByRole('button', { name: 'Review selected solutions' }));
  return user;
}

describe('Copy solutions from another run', () => {
  beforeEach(() => {
    fetchRequests.mockReset();
    vi.stubGlobal('fetch', fetchRequests);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('reports a failed source run search and searches again on retry', async () => {
    serve([medium, stock], []);
    failFirstRead(fetchRequests, '/api/runs', 'Runs are offline.');
    const user = userEvent.setup();
    await render(
      <RunSolutionsDialog
        runId="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        open
        onOpenChange={vi.fn()}
      />
    );
    await user.click(await screen.findByRole('button', { name: 'Copy from another run' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Runs are offline.');
    await user.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('option', { name: 'Previous run' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('copies a recipe without its source run additions', async () => {
    const feed = {
      ...solution('cccccccc-cccc-4ccc-8ccc-cccccccccccc', { name: 'Feed', lines: [] }),
      additions: [
        {
          id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
          time_hours: 14,
          amount: 50,
          unit: 'mL',
          kind: 'addition' as const,
          actor_name: 'Scientist',
          declared_at: '2026-12-02T09:00:00Z',
        },
      ],
    };
    const user = await review({ recipes: [feed], selected: ['Feed'] });

    expect(screen.queryByRole('region', { name: 'Stated additions' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('heading', { name: 'Solutions' })).toBeVisible();
    expect(writes()).toEqual([
      {
        path: '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions',
        method: 'POST',
        body: { name: 'Feed', lines: [] },
      },
    ]);
  });

  it('prefills editable recipe fields and keeps the scale resolution while dropping bottle events', async () => {
    const feed = solution('cccccccc-cccc-4ccc-8ccc-cccccccccccc', {
      name: 'Bottle feed',
      lot: 'Batch 7',
      channel_metric_id: 'id-bottle',
      density: { form: 'constant', g_per_l: 1186.45, source: 'Supplier sheet' },
      bottle: { resolution_g: 2, change_hours: [1.5, 3] },
      lines: [
        { kind: 'species', species: 'glucose', value: 500, unit: 'g/L' },
        { kind: 'species', species: 'ammonia', value: 28, unit: '% w/w', used_by_cells: 'yes' },
      ],
    });
    const user = await review({ recipes: [feed], selected: ['Bottle feed'] });

    const name = screen.getByRole('textbox', { name: 'Name' });
    expect(name).toHaveValue('Bottle feed');
    expect(screen.getByLabelText('Lot')).toHaveValue('Batch 7');
    expect(screen.getByRole('textbox', { name: 'Density (g/L)' })).toHaveValue('1186.45');
    expect(await screen.findByRole('textbox', { name: 'Scale resolution (g)' })).toHaveValue('2');
    expect(screen.getByLabelText('Bottle changes (elapsed h)')).toHaveValue('');
    const firstLine = within(screen.getByRole('group', { name: 'Line 1' }));
    const secondLine = within(screen.getByRole('group', { name: 'Line 2' }));
    expect(firstLine.getByLabelText('Species or ingredient')).toHaveTextContent('glucose');
    expect(secondLine.getByLabelText('Species or ingredient')).toHaveTextContent('ammonia');
    const value = firstLine.getByLabelText('Value');
    expect(value).toHaveValue('500');
    await user.clear(value);
    await user.type(value, '480');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('heading', { name: 'Solutions' })).toBeVisible();
    expect(writes()).toEqual([
      {
        path: '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions',
        method: 'POST',
        body: {
          name: 'Bottle feed',
          lot: 'Batch 7',
          channel_metric_id: 'id-bottle',
          density: { form: 'constant', g_per_l: 1186.45, source: 'Supplier sheet' },
          bottle: { resolution_g: 2, change_hours: [] },
          lines: [
            { kind: 'species', species: 'glucose', value: 480, unit: 'g/L' },
            { kind: 'species', species: 'ammonia', value: 28, unit: '% w/w', used_by_cells: 'yes' },
          ],
        },
      },
    ]);
  });

  it('reuses the current run stock by name regardless of case', async () => {
    const user = await review({
      existing: [
        solution('11111111-1111-4111-8111-111111111111', { name: 'GLUCOSE STOCK', lines: [] }),
      ],
      selected: ['Basal medium'],
    });
    expect(screen.getByLabelText('Stock solution')).toHaveTextContent('GLUCOSE STOCK');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('heading', { name: 'Solutions' })).toBeVisible();
    expect(writes()).toHaveLength(1);
    expect(writes()[0].body).toEqual({
      name: 'Basal medium',
      lines: [
        {
          kind: 'solution',
          solution_id: '11111111-1111-4111-8111-111111111111',
          value: 20,
          unit: 'mL/L',
        },
      ],
    });
  });

  it('blocks saving an unmatched stock line until the user resolves it', async () => {
    const user = await review({
      existing: [
        solution('11111111-1111-4111-8111-111111111111', { name: 'Alternative stock', lines: [] }),
      ],
      selected: ['Basal medium'],
    });
    const stockField = screen.getByLabelText('Stock solution');
    expect(stockField).toHaveTextContent('Choose a replacement for Glucose stock');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(stockField).toHaveAccessibleDescription('Choose a stock solution.');
    expect(writes()).toEqual([]);
    await chooseOption(stockField, 'Alternative stock', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('heading', { name: 'Solutions' })).toBeVisible();
    expect(writes()[0].body).toEqual({
      name: 'Basal medium',
      lines: [
        {
          kind: 'solution',
          solution_id: '11111111-1111-4111-8111-111111111111',
          value: 20,
          unit: 'mL/L',
        },
      ],
    });
  });

  it('saves the selected stock first and uses its receipt ID in the medium, writing only to this run', async () => {
    const user = await review({ selected: ['Basal medium', 'Glucose stock'] });
    const name = screen.getByRole('textbox', { name: 'Name' });
    expect(name).toHaveValue('Glucose stock');
    expect(writes()).toEqual([]);
    await user.clear(name);
    await user.type(name, 'Renamed stock');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByDisplayValue('Basal medium')).toBeVisible();
    expect(screen.getByLabelText('Stock solution')).toHaveTextContent('Renamed stock');
    expect(writes()).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('heading', { name: 'Solutions' })).toBeVisible();

    expect(writes()).toEqual([
      {
        path: '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions',
        method: 'POST',
        body: {
          name: 'Renamed stock',
          lines: [{ kind: 'species', species: 'glucose', value: 200, unit: 'g/L' }],
        },
      },
      {
        path: '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions',
        method: 'POST',
        body: {
          name: 'Basal medium',
          lines: [
            {
              kind: 'solution',
              solution_id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
              value: 20,
              unit: 'mL/L',
            },
          ],
        },
      },
    ]);
    expect(
      requests().filter(({ path }) => path.includes('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'))
    ).toEqual([
      { path: '/api/runs/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/solutions', method: 'GET' },
    ]);
  });
});
