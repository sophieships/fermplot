import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  runComparisonTemplate,
  studyResponseTemplate,
} from '@/__tests__/fixtures/board-test-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { templatesAPI } from '@/lib/api/endpoints/boards';
import { APIError } from '@/lib/api/errors';
import TemplatesView from '../templates-view';

vi.mock(
  '@/lib/api/endpoints/boards',
  () =>
    ({
      boardsAPI: {
        list: vi.fn(),
        get: vi.fn(),
        create: vi.fn(),
        update: vi.fn(),
        archive: vi.fn(),
      },
      templatesAPI: { list: vi.fn(), preview: vi.fn(), instantiate: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/boards')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));

const list = vi.mocked(templatesAPI.list);
const renderWithProviders = (ui: ReactElement) =>
  renderAt('/', ui, { wrapper: testQueryWrapper() });

beforeEach(() => {
  vi.clearAllMocks();
  list.mockResolvedValue({ schema_version: 1, templates: [runComparisonTemplate()] });
});

describe('starter template catalogue', () => {
  it('holds a skeleton while the catalogue is in flight', async () => {
    list.mockReturnValue(new Promise(() => undefined));
    const { container } = await renderWithProviders(<TemplatesView />);
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
  });

  it('offers a retry when the catalogue cannot be loaded', async () => {
    list.mockRejectedValue(new APIError(500, 'Server error'));
    await renderWithProviders(<TemplatesView />);
    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();

    const calls = list.mock.calls.length;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(calls));
  });

  it('says so when this build ships no template', async () => {
    list.mockResolvedValue({ schema_version: 1, templates: [] });
    await renderWithProviders(<TemplatesView />);
    expect(await screen.findByText('This build ships no starter template.')).toBeInTheDocument();
  });

  it('names every typed slot, its bounds and the items the template generates', async () => {
    await renderWithProviders(<TemplatesView />);
    const slots = await screen.findByRole('region', {
      name: 'Slots of Run comparison with interpretation',
    });
    expect(within(slots).getByText(/Required\. 2–12 entries\./)).toBeInTheDocument();

    const items = screen.getByRole('region', {
      name: 'Items of Run comparison with interpretation',
    });
    expect(within(items).getByText(/1\. Run comparison/)).toBeInTheDocument();
    expect(within(items).getByText(/cites Run comparison/)).toBeInTheDocument();
    expect(screen.queryByText(/run-comparison:v1/)).not.toBeInTheDocument();
  });

  it('names the items a narrative cites by their titles', async () => {
    list.mockResolvedValue({ schema_version: 1, templates: [studyResponseTemplate()] });
    await renderWithProviders(<TemplatesView />);
    const items = await screen.findByRole('region', {
      name: 'Items of Study response table with indicators',
    });
    expect(
      within(items).getByText(', cites Response table and Mean of the selected response')
    ).toBeInTheDocument();
  });
});
