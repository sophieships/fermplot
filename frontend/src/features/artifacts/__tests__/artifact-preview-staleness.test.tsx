import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  createReceipt,
  ids,
  kindsRead,
  previewRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { runAcquisitionPageFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { ArtifactEditor } from '../components/artifact-authoring';
import { emptyDraft } from '../lib/artifact-drafts';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: {
        preview: vi.fn(),
        create: vi.fn(),
        kinds: vi.fn(),
        list: vi.fn(),
        request: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('next/navigation', () => import('@/__tests__/navigation-mock'));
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
vi.mock('../components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));

const RUN_NAME = 'Fed-batch 12';

const preview = vi.mocked(artifactsAPI.preview);
const create = vi.mocked(artifactsAPI.create);

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(artifactsAPI.kinds).mockResolvedValue(kindsRead());
  vi.mocked(runsAPI.list).mockResolvedValue({
    limit: 50,
    offset: 0,
    runs: [runListItemFixture({ id: ids.run, name: RUN_NAME })],
    total: 1,
  });
  vi.mocked(runsAPI.acquisitions).mockResolvedValue(
    runAcquisitionPageFixture({
      run_id: ids.run,
      acquisitions: [],
    })
  );
  vi.mocked(responseInputAPI.metrics, { partial: true, deep: true }).mockResolvedValue({
    metrics: [],
  });
  vi.mocked(metricsAPI.list, { partial: true, deep: true }).mockResolvedValue({ metrics: [] });
});

async function previewTitledRun(user: ReturnType<typeof userEvent.setup>) {
  const onSaved = vi.fn();
  renderWithProviders(
    <ArtifactEditor initial={emptyDraft('timeseries:v1')} onSaved={onSaved} onCancel={vi.fn()} />
  );
  await user.type(screen.getByLabelText('Title'), 'Titer');
  await user.click(await screen.findByRole('checkbox', { name: RUN_NAME }));
  await user.click(screen.getByRole('button', { name: 'Preview' }));
  return onSaved;
}

describe('an artifact preview follows the definition it was prepared from', () => {
  it('hides a preview once the definition is edited after it', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    const user = userEvent.setup();
    await previewTitledRun(user);
    expect(await screen.findByTestId('chart')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Title'), ' run 2');

    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Preview' })).not.toBeInTheDocument();
  });

  it('drops a preview that answers after the definition was edited', async () => {
    let answer!: (read: ReturnType<typeof previewRead>) => void;
    preview.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    const user = userEvent.setup();
    await previewTitledRun(user);
    expect(screen.getByRole('button', { name: 'Preparing preview…' })).toBeDisabled();

    await user.type(screen.getByLabelText('Title'), ' run 2');
    answer(previewRead(artifactFixture('timeseries-v1')));

    expect(await screen.findByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Preview' })).not.toBeInTheDocument();
  });

  it('hides a refusal once the definition is edited after it', async () => {
    preview.mockRejectedValue(new APIError(422, 'Unprocessable', { detail: { code: 'refused' } }));
    const user = userEvent.setup();
    await previewTitledRun(user);
    expect(await screen.findByText(/nothing was prepared/)).toBeInTheDocument();

    await user.type(screen.getByLabelText('Title'), ' run 2');

    expect(screen.queryByText(/nothing was prepared/)).not.toBeInTheDocument();
  });

  it('saves the definition the form holds, not the one previewed before an edit', async () => {
    preview.mockResolvedValue(previewRead(artifactFixture('timeseries-v1')));
    create.mockResolvedValue(createReceipt('artifact'));
    const user = userEvent.setup();
    const onSaved = await previewTitledRun(user);
    expect(await screen.findByTestId('chart')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Title'), ' run 2');
    await user.click(screen.getByRole('button', { name: 'Save artifact' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(preview.mock.calls[0][0]).toMatchObject({ title: 'Titer' });
    expect(create.mock.calls[0][0]).toMatchObject({ title: 'Titer run 2' });
  });
});
