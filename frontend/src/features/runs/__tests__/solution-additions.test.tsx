import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders as render } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { DeclaredSolution } from '@/lib/api/endpoints/run-solutions';
import { RunSolutionsDialog } from '../components/run-solutions-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

const runId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const solution: DeclaredSolution = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  declaration: { name: 'Feed', lines: [] },
  channel: null,
  holds: null,
  not_built: null,
  additions: [],
  actor_name: 'Scientist',
  declared_at: '2026-12-02T09:00:00Z',
};
const addition = {
  id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
  time_hours: 14,
  amount: 50,
  unit: 'mL',
  kind: 'addition' as const,
  actor_name: 'Scientist',
  declared_at: '2026-12-02T10:00:00Z',
};
const withChannel: DeclaredSolution = {
  ...solution,
  declaration: { name: 'Feed', lines: [], channel_metric_id: 'id-pump' },
  channel: { id: 'id-pump', code: 'pump', name: 'Pump volume' },
};

async function open(existing = solution, action = 'Edit Feed') {
  const server = { solution: existing };
  const write = vi.fn<(path: string, init?: RequestInit) => Response | Promise<Response>>();
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const { pathname } = new URL(input);
    if (init?.method && init.method !== 'GET') return write(pathname, init);
    if (pathname === `/api/runs/${runId}/solutions`)
      return jsonResponse({ run_id: runId, solutions: [server.solution] });
    if (pathname === '/api/metrics')
      return jsonResponse({
        metrics: [
          metricFixture('pump', 'Pump volume', { quantity_kind: 'cumulative_volume_delivered' }),
        ],
        total: 1,
      });
    throw new Error(`Unexpected GET ${pathname}`);
  });
  const user = userEvent.setup();
  await render(<RunSolutionsDialog runId={runId} open onOpenChange={vi.fn()} />);
  await user.click(await screen.findByRole('button', { name: action }));
  return { user, write, server };
}

async function fillAddition(user: ReturnType<typeof userEvent.setup>, amount = '50') {
  await user.type(screen.getByRole('textbox', { name: 'Elapsed h' }), '14');
  await user.type(screen.getByRole('textbox', { name: 'Amount' }), amount);
  await chooseOption(screen.getByLabelText('Unit'), 'mL', user);
}

function receipt(operation: string, status: number) {
  return jsonResponse(
    {
      receipt_id: 'receipt',
      idempotency_key: 'key',
      operation,
      status_code: status,
      committed_at: '2026-12-02T10:00:00Z',
      result: { kind: 'run_solution_addition', id: addition.id, data_revision: '2' },
    },
    { status }
  );
}

describe('Stated additions', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('lists additions in server order and counts them on the solution card', async () => {
    const { user } = await open({
      ...solution,
      additions: [
        addition,
        {
          id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
          time_hours: 14,
          amount: 1,
          unit: 'L',
          kind: 'initial_charge',
          actor_name: 'Operator',
          declared_at: '2026-12-02T11:00:00Z',
        },
      ],
    });

    const table = screen.getByRole('table', { name: 'Stated additions' });
    const rows = within(table).getAllByRole('row').slice(1);
    expect(
      rows.map((row) =>
        within(row)
          .getAllByRole('cell')
          .slice(0, 5)
          .map((cell) => cell.textContent)
      )
    ).toEqual([
      ['14', '50', 'mL', 'Addition', 'Scientist'],
      ['14', '1', 'L', 'Initial charge', 'Operator'],
    ]);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('2 stated additions')).toBeVisible();
  });

  it('offers only mass and volume units supported for addition entry', async () => {
    const { user } = await open();
    await user.click(screen.getByLabelText('Unit'));
    const options = await screen.findAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual(['g', 'kg', 'mL', 'L']);
  });

  it('adds 50 mL at 14 h and refreshes the open editor', async () => {
    const { user, write, server } = await open();
    let respond!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      respond = resolve;
    });
    write.mockImplementation(() => {
      server.solution = { ...solution, additions: [addition] };
      return pending;
    });
    const name = screen.getByRole('textbox', { name: 'Name' });
    await user.type(name, ' A');
    await fillAddition(user);
    await user.click(screen.getByRole('button', { name: 'Add addition' }));
    expect(screen.getByLabelText('Delivery channel')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    respond(receipt('run.solution.addition.add', 201));

    expect(await screen.findByRole('button', { name: 'Remove 50 mL at 14 h' })).toBeVisible();
    expect(write).toHaveBeenCalledExactlyOnceWith(
      '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/additions',
      expect.objectContaining({ method: 'POST' })
    );
    const init = write.mock.calls[0][1];
    expect(JSON.parse(String(init?.body))).toEqual({ time_hours: 14, amount: 50, unit: 'mL' });
    expect(new Headers(init?.headers).get('Idempotency-Key')).toMatch(/^ui-/);
    expect(name).toHaveValue('Feed A');
    expect(screen.getByLabelText('Delivery channel')).toBeDisabled();
  });

  it.each(['0', '-50'])('refuses an amount of %s before sending', async (amount) => {
    const { user, write } = await open();
    await fillAddition(user, amount);
    await user.click(screen.getByRole('button', { name: 'Add addition' }));

    expect(screen.getByRole('textbox', { name: 'Amount' })).toHaveAccessibleDescription(
      "An addition's amount must be above 0."
    );
    expect(write).not.toHaveBeenCalled();
  });

  it.each([
    ['amount', 'Amount', "An addition's amount must be above 0."],
    ['unit', 'Unit', 'Conversion to volume needs a density.'],
  ])('shows the server refusal for %s on its field', async (field, label, message) => {
    const { user, write } = await open();
    write.mockReturnValue(
      jsonResponse({ detail: { code: 'addition_invalid', field, message } }, { status: 422 })
    );
    await fillAddition(user);
    await user.click(screen.getByRole('button', { name: 'Add addition' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect(screen.getByLabelText(label)).toHaveAccessibleDescription(message);
    expect(screen.getByRole('textbox', { name: 'Amount' })).toHaveValue('50');
  });

  it('shows a channel conflict in the additions section after refreshing', async () => {
    const { user, write, server } = await open();
    write.mockImplementation(() => {
      server.solution = withChannel;
      return jsonResponse(
        {
          detail: {
            code: 'solution_has_channel',
            message: "Solution 'Feed' uses a channel and takes no stated additions.",
          },
        },
        { status: 409 }
      );
    });
    await fillAddition(user);
    await user.click(screen.getByRole('button', { name: 'Add addition' }));

    const region = screen.getByRole('region', { name: 'Stated additions' });
    expect(await within(region).findByRole('alert')).toHaveTextContent(
      "Solution 'Feed' uses a channel and takes no stated additions."
    );
  });

  it('removes the last addition and re-enables the channel control', async () => {
    const { user, write, server } = await open({ ...solution, additions: [addition] });
    const channel = screen.getByLabelText('Delivery channel');
    expect(channel).toBeDisabled();
    expect(channel).toHaveAccessibleDescription('Remove the stated additions to name a channel.');
    expect(screen.getByText('Remove the stated additions to name a channel.')).toBeVisible();
    write.mockImplementation(() => {
      server.solution = solution;
      return receipt('run.solution.addition.remove', 200);
    });
    await user.click(screen.getByRole('button', { name: 'Remove 50 mL at 14 h' }));

    expect(channel).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Remove 50 mL at 14 h' })).not.toBeInTheDocument();
    expect(write).toHaveBeenCalledExactlyOnceWith(
      '/api/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/solutions/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/additions/dddddddd-dddd-4ddd-8ddd-dddddddddddd',
      expect.objectContaining({ method: 'DELETE' })
    );
    expect(new Headers(write.mock.calls[0][1]?.headers).get('Idempotency-Key')).toMatch(/^ui-/);
  });

  it('keeps addition controls hidden until a channel removal is saved', async () => {
    const { user } = await open(withChannel);
    expect(screen.queryByRole('region', { name: 'Stated additions' })).not.toBeInTheDocument();
    await chooseOption(screen.getByLabelText('Delivery channel'), 'None', user);
    expect(screen.queryByRole('region', { name: 'Stated additions' })).not.toBeInTheDocument();
  });

  it('keeps addition controls hidden on a new solution', async () => {
    await open(solution, 'Declare solution');
    expect(screen.queryByRole('region', { name: 'Stated additions' })).not.toBeInTheDocument();
  });

  it('does not submit the solution when Enter is pressed in an addition field', async () => {
    const { user, write } = await open();
    await user.type(screen.getByRole('textbox', { name: 'Elapsed h' }), '14{Enter}');
    await user.type(screen.getByRole('textbox', { name: 'Amount' }), '50{Enter}');

    expect(write).not.toHaveBeenCalled();
    expect(screen.getByRole('heading', { name: 'Edit solution' })).toBeVisible();
  });
});
