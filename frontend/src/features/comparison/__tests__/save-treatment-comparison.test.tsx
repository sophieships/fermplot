import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, refusal } from '@/__tests__/fetch-stub';
import { createReceipt, previewRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import {
  frozenTreatments,
  GLUCOSE_PANEL,
  reviewedTreatments,
  TITER_PANEL,
  titerByMethod,
} from '@/__tests__/fixtures/treatment-comparison';
import type { ArtifactSpec } from '@/lib/validation/artifacts.schema';
import CompareView from '../compare-view';
import {
  renderView,
  series,
  serveCompare,
  serveTreatments,
  stubCompareApi,
} from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

const ARTIFACTS = '/api/artifacts';
const PREVIEW = '/api/artifacts/preview';
type SavedSpec = Extract<ArtifactSpec, { kind: 'treatment_comparison:v1' }>;

let api: ApiFetchStub;
let live: ReturnType<typeof reviewedTreatments>;

const specOf = (request: { body: unknown }) => (request.body as { spec: SavedSpec }).spec;

beforeEach(() => {
  api = stubCompareApi();
  live = reviewedTreatments();
  live.series = live.runs.map(({ id }) => series(id));
  serveCompare(api, () => live);
  api.on('get', '/api/boards', { schema_version: 1, items: [], next_cursor: null });
  api.on('post', ARTIFACTS, createReceipt('artifact'));
  api.on('post', PREVIEW, (request) => ({
    ...previewRead(frozenTreatments(live, specOf(request).display)),
    kind: 'treatment_comparison:v1' as const,
  }));
});

async function openDialog({
  metrics = 'product_concentration,glucose',
  cols = 'product_concentration:last,product_concentration:at_t:10',
  extra = '',
  before = async () => {},
}: {
  metrics?: string;
  cols?: string;
  extra?: string;
  before?: (user: ReturnType<typeof userEvent.setup>) => Promise<void>;
} = {}) {
  const user = userEvent.setup();
  await renderView(
    <CompareView />,
    `runs=${live.request.run_ids.join(',')}&align=elapsed&group=treatment&metrics=${metrics}&cols=${cols}${extra}`,
    'technician'
  );
  await screen.findByTestId('treatment-strip');
  await before(user);
  const trigger = screen.getByRole('button', { name: 'Save as artifact' });
  await waitFor(() => expect(trigger).toBeEnabled());
  await user.click(trigger);
  const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
  await dialog.findByRole('button', { name: 'Cancel' });
  return { user, dialog };
}

type Dialog = Awaited<ReturnType<typeof openDialog>>['dialog'];
const option = (dialog: Dialog, name: string) => dialog.getByRole('radio', { name });
const saveButton = (dialog: Dialog) =>
  dialog.getByRole('button', { name: 'Save treatment comparison' });
const preview = (dialog: Dialog) => within(dialog.getByRole('region', { name: 'Preview' }));

describe('saving a grouped comparison', () => {
  it('saves the reviewed treatments after showing the result the server computed', async () => {
    const computed = deferredReply<ReturnType<typeof previewRead>>();
    api.on('post', PREVIEW, () => computed.promise);
    const { user, dialog } = await openDialog();
    expect(option(dialog, 'Treatment comparison')).toBeChecked();
    expect(saveButton(dialog)).toBeDisabled();
    computed.resolve({ ...previewRead(frozenTreatments(live)), kind: 'treatment_comparison:v1' });

    const pane = preview(dialog);
    expect(await pane.findByTestId('treatment-strip')).toHaveTextContent('Control');
    expect(pane.getByRole('region', { name: 'Treatment summary' })).toHaveTextContent('3.75');
    expect(api.requestsTo('post', ARTIFACTS)).toHaveLength(0);

    const title = dialog.getByRole('textbox', { name: 'Title' });
    expect(title).toHaveValue('Product Concentration +1 · 2 treatments');
    await user.clear(title);
    expect(saveButton(dialog)).toBeDisabled();
    await user.type(title, 'Feed study');
    expect(api.requestsTo('post', PREVIEW)).toHaveLength(1);
    await user.click(saveButton(dialog));

    expect(await dialog.findByRole('link', { name: 'Open artifact' })).toBeVisible();
    const saved = specOf(api.lastRequest('post', ARTIFACTS));
    expect(saved).toEqual({
      kind: 'treatment_comparison:v1',
      schema_version: 1,
      title: 'Feed study',
      request: {
        run_ids: live.request.run_ids,
        metrics: ['product_concentration', 'glucose'],
        alignment: 'relative',
        event_anchor_kind: null,
        phase_filter: null,
        requested_unit: null,
        quality: ['good', 'suspect'],
        max_points_per_series: 300,
        compatibility_mode: 'warn',
        at_times: [{ metric_code: 'product_concentration', requested_hours: 10 }],
      },
      display: {
        spread: 'sd',
        units: 'strict',
        view: 'grid',
        panel_ids: [TITER_PANEL, GLUCOSE_PANEL],
        summary_columns: [
          { metric_code: 'product_concentration', aggregation: 'last' },
          { metric_code: 'product_concentration', aggregation: 'at_t', requested_hours: 10 },
        ],
      },
      capture: {
        fingerprint: live.fingerprint,
        catalog_fingerprint: live.catalog_fingerprint,
        input_revisions: live.input_revisions,
        at_times: [{ metric_code: 'product_concentration', requested_hours: 10 }],
      },
    });
    expect(specOf(api.lastRequest('post', PREVIEW))).toEqual({
      ...saved,
      title: expect.any(String),
    });
  });

  it('keeps an omitted anchor omitted, since null asks for no event', async () => {
    live.request.event_anchor_kind = undefined;
    const { dialog } = await openDialog();
    await preview(dialog).findByTestId('treatment-strip');
    expect(specOf(api.lastRequest('post', PREVIEW)).request).not.toHaveProperty(
      'event_anchor_kind'
    );
  });

  it('records that the reviewed comparison read no requested time', async () => {
    live.request.at_times = undefined;
    const { dialog } = await openDialog({ cols: 'product_concentration:last' });
    await preview(dialog).findByTestId('treatment-strip');
    expect(specOf(api.lastRequest('post', PREVIEW)).capture.at_times).toEqual([]);
  });

  it('names the treatments, sizes and settings that will be saved', async () => {
    const { dialog } = await openDialog({ extra: '&band=ci' });
    const summary = dialog.getByLabelText('What will be saved');
    for (const text of [
      'Control · n = 3',
      'High feed · n = 2',
      'FP-510-R05',
      'Glucose (g/L)',
      'Run mean · 95% CI across runs',
      'Linear, full range',
      'good, suspect',
    ])
      expect(within(summary).getByText(text)).toBeVisible();
    expect(within(summary).getByText(/Final Product Concentration/)).toHaveTextContent('at 10 h');
  });

  it('saves the individual runs only when they are chosen', async () => {
    const { user, dialog } = await openDialog();
    await user.click(option(dialog, 'Individual runs'));
    expect(dialog.getByText(/Treatment grouping is not saved/)).toBeVisible();
    await user.click(dialog.getByRole('button', { name: 'Save individual runs' }));
    await dialog.findByRole('link', { name: 'Open artifact' });
    expect(specOf(api.lastRequest('post', ARTIFACTS)).kind).toBe('timeseries:v1');
  });

  it('saves more than twelve runs as treatments and says why not as runs', async () => {
    const { search } = serveTreatments(api, [7, 7]);
    await renderView(<CompareView />, search, 'technician');
    const trigger = await screen.findByRole('button', { name: 'Save as artifact' });
    await waitFor(() => expect(trigger).toBeEnabled());
    await userEvent.click(trigger);
    const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
    expect(option(dialog, 'Treatment comparison')).toBeChecked();
    expect(option(dialog, 'Individual runs')).toBeDisabled();
    expect(option(dialog, 'Individual runs')).toHaveAccessibleDescription(
      'Saved selections accept up to 12 runs.'
    );
  });

  it('saves an assay chart, which individual runs cannot hold', async () => {
    const { dialog } = await openDialog({ metrics: 'glucose', cols: 'glucose:last' });
    expect(option(dialog, 'Individual runs')).toHaveAccessibleDescription(
      'Saved selections hold sensor channels only.'
    );
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    expect(specOf(api.lastRequest('post', PREVIEW)).display.panel_ids).toEqual([GLUCOSE_PANEL]);
  });

  it('says that the individual run lines on screen are not saved', async () => {
    const { dialog } = await openDialog({
      before: (user) => user.click(screen.getByRole('checkbox', { name: 'Individual runs' })),
    });
    expect(dialog.getByText(/individual run lines on screen are not saved/)).toBeVisible();
  });

  it('saves the metrics Overlay draws and names the ones it does not', async () => {
    const { dialog } = await openDialog({
      extra: '&view=overlay',
      before: async (user) => {
        const overlay = within(await screen.findByTestId('compare-overlay'));
        await user.click(overlay.getByRole('button', { name: 'Product Concentration' }));
      },
    });
    expect(dialog.getByText('Saved without a chart: Product Concentration.')).toBeVisible();
    expect(await preview(dialog).findByTestId('compare-overlay')).toHaveTextContent('Glucose');
    expect(specOf(api.lastRequest('post', PREVIEW)).display).toMatchObject({
      view: 'overlay',
      panel_ids: [GLUCOSE_PANEL],
    });
  });

  it('counts the charts Overlay leaves out of a metric and keeps their summary columns', async () => {
    live = { ...titerByMethod(3), series: live.series };
    const { dialog } = await openDialog({
      metrics: 'product_concentration',
      cols: 'product_concentration:last',
      extra: '&view=overlay',
    });
    expect(
      dialog.getByText('Saved without a chart: 1 of 3 Product Concentration charts.')
    ).toBeVisible();
    const table = await preview(dialog).findByRole('region', { name: 'Treatment summary' });
    expect(within(table).getAllByRole('columnheader', { name: /^Final/ })).toHaveLength(3);
  });

  it('names a summary column it cannot save', async () => {
    const { dialog } = await openDialog({ cols: 'product_concentration:last,do:mean' });
    expect(
      dialog.getByText('Summary columns for metrics that are not selected are not saved: do.')
    ).toBeVisible();
  });

  it('offers only individual runs past the chart limit', async () => {
    live = { ...titerByMethod(25), series: live.series };
    const { dialog } = await openDialog({ metrics: 'product_concentration' });
    expect(option(dialog, 'Treatment comparison')).toHaveAccessibleDescription(
      'A saved treatment comparison holds up to 24 charts; this one draws 25. Choose fewer metrics.'
    );
    expect(option(dialog, 'Individual runs')).toBeChecked();
  });

  it.each([
    [
      409,
      { code: 'compare_capture_inputs_changed' },
      'The comparison inputs changed. Open the current comparison to save its evidence.',
    ],
    [
      413,
      {
        code: 'artifact_payload_too_large',
        payload_bytes: 7_340_032,
        max_payload_bytes: 5_242_880,
      },
      'The prepared evidence is 7.0 MiB. The limit is 5.0 MiB. Narrow the selection and try again.',
    ],
    [
      413,
      { code: 'artifact_too_many_inputs', used: 5000, limit: 4096 },
      'This selection reads 5,000 inputs. The limit is 4,096. Narrow the selection and try again.',
    ],
  ])(
    'keeps Save closed when the preview is refused with %i %o',
    async (status, detail, message) => {
      api.on('post', PREVIEW, refusal(status, detail));
      const { dialog } = await openDialog();
      expect(await dialog.findByRole('alert')).toHaveTextContent(message);
      expect(saveButton(dialog)).toBeDisabled();
      expect(dialog.getByRole('button', { name: 'Preview' })).toBeEnabled();
    }
  );

  it('reports a comparison that changed between the preview and Save', async () => {
    api.on('post', ARTIFACTS, refusal(409, { code: 'compare_capture_inputs_changed' }));
    const { user, dialog } = await openDialog();
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    expect(await dialog.findByRole('alert')).toHaveTextContent('The comparison inputs changed.');
    expect(dialog.queryByRole('link', { name: 'Open artifact' })).not.toBeInTheDocument();
    await waitFor(() => expect(option(dialog, 'Individual runs')).toBeEnabled());
  });

  it('keeps the choice and the dialog until the save is answered', async () => {
    const answer = deferredReply<ReturnType<typeof createReceipt>>();
    api.on('post', ARTIFACTS, () => answer.promise);
    const { user, dialog } = await openDialog();
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    await user.click(option(dialog, 'Individual runs'));
    expect(option(dialog, 'Treatment comparison')).toBeChecked();
    expect(dialog.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    await user.keyboard('{Escape}');
    answer.resolve(createReceipt('artifact'));
    expect(await dialog.findByRole('link', { name: 'Open artifact' })).toBeVisible();
    expect(api.requestsTo('post', ARTIFACTS)).toHaveLength(1);
  });

  it('keeps the choice while a save may have been applied, and retries the same one', async () => {
    api.on('post', ARTIFACTS, refusal(503, 'unavailable'));
    const { user, dialog } = await openDialog();
    await waitFor(() => expect(saveButton(dialog)).toBeEnabled());
    await user.click(saveButton(dialog));
    expect(await dialog.findByRole('alert')).toHaveTextContent('could not be confirmed');
    await user.click(option(dialog, 'Individual runs'));
    await user.click(saveButton(dialog));
    await waitFor(() => expect(api.requestsTo('post', ARTIFACTS)).toHaveLength(2));
    const [first, second] = api
      .requestsTo('post', ARTIFACTS)
      .map(({ headers }) => headers.get('Idempotency-Key'));
    expect(second).toBe(first);
  });

  it('does not open Save on evidence this version cannot draw', async () => {
    api.on('post', PREVIEW, {
      ...previewRead({ ...frozenTreatments(live), summary_inputs: undefined }),
      kind: 'treatment_comparison:v1',
    });
    const { dialog } = await openDialog();
    await waitFor(() => expect(preview(dialog).getByRole('alert')).toBeVisible());
    expect(saveButton(dialog)).toBeDisabled();
  });
});
