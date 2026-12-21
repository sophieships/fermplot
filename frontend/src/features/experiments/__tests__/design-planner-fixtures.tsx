import { fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import { ExperimentDesign } from '../components/experiment-design';
import { experiment, plan, respond } from './analysis-plan-fixtures';
import { factor, id, snapshot } from './experiment-design-fixtures';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'viewer',
    principal: { active_workspace: { role: 'viewer' } },
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: (operation: string) => operation === 'experiments.read',
    retains: () => false,
  }),
}));
afterEach(() => vi.unstubAllGlobals());

export const pressure = 'aaaaaaaa-1111-4222-8333-444444444444';
export const unit = 'bbbbbbbb-1111-4222-8333-444444444444';
export const factors = [
  factor,
  {
    ...factor,
    id: pressure,
    position: 2,
    name: 'Pressure',
    active_version: {
      ...factor.active_version,
      id: pressure,
      name: 'Pressure',
      unit_id: unit,
      dimensionless: false,
    },
  },
];
export function design(row = experiment) {
  return <ExperimentDesign experiment={row} active onAssignRuns={vi.fn()} />;
}

export async function renderPlanner(
  route: 'preview' | 'sizing',
  preview: () => Response | Promise<Response>,
  axes = factors
) {
  const requests: RequestInit[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(async (input, init) => {
      const path = new URL(String(input)).pathname;
      if (path.endsWith('/analysis-plan')) return respond(plan, snapshot.etag);
      if (path.endsWith('/factors'))
        return jsonResponse(
          { ...snapshot.data, factors: axes, total: axes.length },
          { headers: { ETag: snapshot.etag } }
        );
      if (path === '/api/units') return jsonResponse([{ id: unit, symbol: 'kPa' }]);
      if (path === `/api/experiments/${id}/design-proposals/${route}` && init?.method === 'POST') {
        requests.push(init);
        return preview();
      }
      throw new Error(`Unexpected request to ${path}`);
    })
  );
  const client = createTestQueryClient();
  const view = await renderAt('/', design(), { wrapper: testQueryWrapper(client) });
  const user = userEvent.setup();
  await user.click(await screen.findByRole('tab', { name: 'Planner' }));
  await screen.findByRole('region', { name: 'Run planner' });
  return { requests, client, user, ...view };
}

export function cells(row: HTMLElement) {
  return within(row)
    .getAllByRole('cell')
    .map((cell) => cell.textContent);
}

export function field(name: RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
}
