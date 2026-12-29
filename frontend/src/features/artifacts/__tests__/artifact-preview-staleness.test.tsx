import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { type ApiFetchStub, deferredBody, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { createReceipt, previewRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { renderWithProviders } from '@/__tests__/test-utils';
import { ArtifactEditor } from '../components/artifact-authoring';
import { emptyDraft } from '../lib/artifact-drafts';
import { ARTIFACTS, PREVIEW, stubPickers } from './artifact-api-stub';

vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string } }) => (
    <div data-testid="chart">{chart.metricName}</div>
  ),
}));

const RUN_NAME = 'Fed-batch 12';

let api: ApiFetchStub;

beforeEach(() => {
  api = stubApiFetch();
  stubPickers(api);
  api.on('post', PREVIEW, previewRead(artifactFixture('timeseries-v1')));
});

async function previewTitledRun(user: ReturnType<typeof userEvent.setup>) {
  const onSaved = vi.fn();
  await renderWithProviders(
    <ArtifactEditor initial={emptyDraft('timeseries:v1')} onSaved={onSaved} onCancel={vi.fn()} />,
    { auth: { role: 'technician' } }
  );
  await user.type(screen.getByLabelText('Title'), 'Titer');
  await user.click(await screen.findByRole('checkbox', { name: RUN_NAME }));
  await user.click(screen.getByRole('button', { name: 'Preview' }));
  return onSaved;
}

describe('an artifact preview follows the definition it was prepared from', () => {
  it('hides a preview once the definition is edited after it', async () => {
    const user = userEvent.setup();
    await previewTitledRun(user);
    expect(await screen.findByTestId('chart')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Title'), ' run 2');

    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Preview' })).not.toBeInTheDocument();
  });

  it('drops a preview that answers after the definition was edited', async () => {
    const answer = deferredBody<ReturnType<typeof previewRead>>();
    api.on('post', PREVIEW, answer.response);
    const user = userEvent.setup();
    await previewTitledRun(user);
    expect(screen.getByRole('button', { name: 'Preparing preview…' })).toBeDisabled();

    await user.type(screen.getByLabelText('Title'), ' run 2');
    expect(api.lastRequest('post', PREVIEW).signal?.aborted).toBe(true);
    await act(async () => {
      answer.resolve(previewRead(artifactFixture('timeseries-v1')));
      await new Promise((settled) => setTimeout(settled));
    });

    expect(await screen.findByRole('button', { name: 'Preview' })).toBeEnabled();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Preview' })).not.toBeInTheDocument();
  });

  it('hides a refusal once the definition is edited after it', async () => {
    api.on('post', PREVIEW, refusal(422, { code: 'refused' }));
    const user = userEvent.setup();
    await previewTitledRun(user);
    expect(await screen.findByText(/nothing was prepared/)).toBeInTheDocument();

    await user.type(screen.getByLabelText('Title'), ' run 2');

    expect(screen.queryByText(/nothing was prepared/)).not.toBeInTheDocument();
  });

  it('saves the definition the form holds, not the one previewed before an edit', async () => {
    api.on('post', ARTIFACTS, createReceipt('artifact'));
    const user = userEvent.setup();
    const onSaved = await previewTitledRun(user);
    expect(await screen.findByTestId('chart')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Title'), ' run 2');
    await user.click(screen.getByRole('button', { name: 'Save artifact' }));

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(api.requestsTo('post', PREVIEW)[0].body).toMatchObject({ spec: { title: 'Titer' } });
    expect(api.requestsTo('post', ARTIFACTS)[0].body).toMatchObject({
      spec: { title: 'Titer run 2' },
    });
  });
});
