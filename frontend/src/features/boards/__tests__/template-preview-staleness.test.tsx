import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import {
  boardReceipt,
  completeBinding,
  runComparisonTemplate,
  templatePreview,
} from '@/__tests__/fixtures/board-test-fixtures';
import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import { runAcquisitionPageFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { navigation } from '@/__tests__/navigation-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { templatesAPI } from '@/lib/api/endpoints/boards';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { runsAPI } from '@/lib/api/endpoints/runs';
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
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { list: vi.fn(), acquisitions: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock(
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({
      responseInputAPI: { metrics: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/response-input-discovery')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: () => <div data-testid="chart" />,
}));

const preview = vi.mocked(templatesAPI.preview);
const instantiate = vi.mocked(templatesAPI.instantiate);
const METRIC = '0e7c0c0b-d266-4b06-829d-9607ec6c5481';

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(templatesAPI.list).mockResolvedValue({
    schema_version: 1,
    templates: [runComparisonTemplate()],
  });
  vi.mocked(runsAPI.list).mockResolvedValue({
    limit: 50,
    offset: 0,
    runs: [
      runListItemFixture({ id: '64810e7e-e135-4bac-88bb-76d9e68a1663', name: 'Fed-batch 12' }),
      runListItemFixture({ id: '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699', name: 'Fed-batch 13' }),
    ],
    total: 2,
  });
  vi.mocked(runsAPI.acquisitions).mockResolvedValue(
    runAcquisitionPageFixture({ acquisitions: [] })
  );
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [selectedMetricFixture({ id: METRIC })],
    catalogue_epoch: '1',
  });
  vi.mocked(metricsAPI.list).mockResolvedValue({
    metrics: [metricFixture('titer', 'Titer', { id: METRIC })],
    total: 1,
  });
});

async function previewCompleteBinding() {
  renderWithProviders(<TemplatesView />);
  await userEvent.click(await screen.findByRole('button', { name: 'Bind this template' }));
  await completeBinding();
  await userEvent.click(screen.getByRole('button', { name: 'Preview' }));
}

describe('a template preview follows the binding it was prepared from', () => {
  it('hides a preview once a slot is edited after it', async () => {
    preview.mockResolvedValue(templatePreview());
    await previewCompleteBinding();
    expect(await screen.findByRole('region', { name: 'Template preview' })).toBeInTheDocument();

    await userEvent.type(screen.getByRole('textbox', { name: /^Narrative/ }), ' Again.');

    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('drops a preview that answers after a slot was edited', async () => {
    let answer!: (read: ReturnType<typeof templatePreview>) => void;
    preview.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await previewCompleteBinding();
    expect(screen.getByRole('button', { name: 'Preparing preview…' })).toBeDisabled();

    await userEvent.click(screen.getByRole('checkbox', { name: 'Fed-batch 13' }));
    answer(templatePreview());

    expect(await screen.findByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
  });

  it('instantiates the binding the form holds, not the one previewed before an edit', async () => {
    preview.mockResolvedValue(templatePreview());
    instantiate.mockResolvedValue(
      boardReceipt({ operation: 'templates.instantiate', status_code: 201 })
    );
    await previewCompleteBinding();
    expect(await screen.findByRole('region', { name: 'Template preview' })).toBeInTheDocument();

    await userEvent.type(screen.getByRole('textbox', { name: /^Board title/ }), ' 2');
    expect(screen.queryByRole('region', { name: 'Template preview' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

    await waitFor(() => expect(instantiate).toHaveBeenCalled());
    expect(preview.mock.calls[0][1]).toMatchObject({ title: 'Aeration study' });
    expect(instantiate.mock.calls[0][1]).toMatchObject({ title: 'Aeration study 2' });
  });
});

it('keeps template creation closed for an unfamiliar committed result kind', async () => {
  const receipt = boardReceipt();
  Reflect.set(receipt.result, 'kind', 'scheduled_board');
  instantiate.mockResolvedValue(receipt);
  renderWithProviders(<TemplatesView />);
  await userEvent.click(await screen.findByRole('button', { name: 'Bind this template' }));
  await completeBinding();
  await userEvent.click(screen.getByRole('button', { name: 'Create the board' }));

  expect(
    await screen.findByText('Board created. The board link is unavailable.')
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Create the board' })).toBeNull();
  expect(instantiate).toHaveBeenCalledTimes(1);
  expect(navigation.push).not.toHaveBeenCalled();
});
