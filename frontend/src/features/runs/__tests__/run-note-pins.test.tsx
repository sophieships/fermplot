import { fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GridComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import type { EChartsInstance } from 'echarts-for-react';
import { useLayoutEffect } from 'react';
import { expect, it, vi } from 'vitest';
import { runDataWireFixture } from '@/__tests__/fixtures/run';
import type { Note } from '@/lib/api/endpoints/notes';
import type { components } from '@/lib/api/generated/openapi';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import { renderPage, serveRunPage } from './run-detail-page';

// Use a measured SVG axis in place of the browser canvas in happy-dom.
vi.mock('@/components/charts/echart', () => ({
  EChart: ({ onChartReady }: { onChartReady: (instance: EChartsInstance) => void }) => {
    useLayoutEffect(() => {
      echarts.use([GridComponent, SVGRenderer]);
      const instance = echarts.init(null, null, {
        renderer: 'svg',
        ssr: true,
        width: 640,
        height: 300,
      });
      instance.setOption({
        xAxis: { type: 'value', min: 0, max: 24 },
        yAxis: { type: 'value' },
        series: [],
      });
      onChartReady(instance);
      return () => instance.dispose();
    }, [onChartReady]);
    return <div data-testid="plot" />;
  },
}));

function relative(source: string): components['schemas']['RunDataVariable'] {
  const descriptor = fixtureDescriptor('run-1');
  descriptor.view.run_origin_ts_utc = null;
  descriptor.view.run_origin_kind = null;
  descriptor.acquisition.native_origin = {
    kind: 'source_relative',
    schema_version: 1,
    data_source_id: source,
  };
  const times = [0, 14, 24];
  return {
    acquisition_id: descriptor.acquisition.id,
    descriptor,
    observation_origins: times.map((_, row_index) => ({
      kind: 'source_cell',
      data_source_id: source,
      column_name: 'pH',
      row_index,
    })),
    series_id: source,
    variable_name: 'ph',
    variable_display_name: 'Acidity (pH)',
    unit: null,
    times,
    values: [7.1, 7, 6.9],
    qualities: 'good',
    median_interval_hours: 12,
    breaks: [],
    terminal_gap_reason: null,
    original_point_count: 3,
    downsampled: false,
  };
}

const path = '/api/notes/{subject}/{subject_id}';
const note: Note = {
  id: 'n',
  run_id: 'run-1',
  run_name: 'Run A',
  experiment_id: null,
  parent_id: null,
  principal_id: 'p',
  actor_name: 'Pat',
  created_at: '2026-05-01T00:00:00Z',
  edited_at: null,
  time_hours: 14,
  data_source_id: null,
  column_name: null,
  row_index: null,
  text: 'Foam',
};

async function openPlot(
  sources: string[],
  initial: Note[],
  search = '',
  role: 'scientist' | 'viewer' = 'scientist'
) {
  const api = serveRunPage();
  const rows = [...initial];
  api.on('get', path, () => [...rows]);
  api.on('post', path, ({ body }) => {
    const { point } = body as components['schemas']['NoteCreate'];
    rows.push({ ...note, ...point });
    return {
      receipt_id: 'receipt',
      committed_at: note.created_at,
      idempotency_key: 'key',
      operation: 'note.create',
      status_code: 200,
      result: { id: note.id },
    };
  });
  api.on('get', '/api/runs/{run_id}/ingestions', { run_id: 'run-1', jobs: [] });
  api.on(
    'get',
    '/api/runs/{run_id}/data',
    runDataWireFixture({
      data_revision: '0',
      variables: sources.map(relative),
      unified_time: [0, 14, 24],
      metric_definitions: [{ code: 'ph', measurement_category: 'process_variable' }],
    })
  );
  await renderPage(`/runs/run-1?tab=data${search}`, { auth: { role } });
  await screen.findAllByTestId('plot');
  return api;
}

it('opens an elapsed-hour pin on a single CSV clock without a run origin', async () => {
  const user = userEvent.setup();
  const api = await openPlot(['probe'], []);
  await user.click(await screen.findByRole('button', { name: 'Notes (0)' }));
  await user.type(screen.getByRole('textbox', { name: 'New note' }), note.text ?? '');
  await user.click(screen.getByRole('combobox', { name: 'Pin note' }));
  await user.click(await screen.findByRole('option', { name: 'Pin to time' }));
  await user.type(screen.getByLabelText('Elapsed hours'), '14');
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Foam')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({ text: 'Foam', time_hours: 14 });
  await user.keyboard('{Escape}');
  await user.click(await screen.findByRole('button', { name: 'Open note at 14 h' }));
  expect(screen.getByText('Foam')).toBeVisible();
});

it('only offers reading pins across independent CSV clocks', async () => {
  const user = userEvent.setup();
  await openPlot(
    ['probe', 'pump'],
    [
      note,
      {
        ...note,
        id: 'cell',
        data_source_id: 'pump',
        column_name: 'pH',
        row_index: 1,
        time_hours: 12,
      },
    ]
  );
  expect(await screen.findByRole('button', { name: 'Open note at 12 h' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Open note at 14 h' })).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Notes (2)' }));
  await user.click(screen.getByRole('combobox', { name: 'Pin note' }));
  expect(await screen.findByRole('option', { name: 'Pin to reading' })).toBeVisible();
  expect(screen.queryByRole('option', { name: 'Pin to time' })).toBeNull();
});

it('shows an existing time pin on the relative overlay before the discussion opens', async () => {
  const api = await openPlot(['probe'], [note], '&layout=overlay&invalidated=1');
  expect(await screen.findByRole('button', { name: 'Open note at 14 h' })).toBeVisible();
  expect(api.requestsTo('get', '/api/runs/{run_id}/data')).toHaveLength(1);
});

it('pins the keyboard-selected reading to its exact source cell', async () => {
  const user = userEvent.setup();
  const api = await openPlot(['probe'], []);
  const inspect = await screen.findByRole('button', { name: /Inspect reading for Acidity/ });
  inspect.focus();
  await user.keyboard('{Enter}');
  const slider = await screen.findByRole('slider', { name: 'Reading' });
  fireEvent.change(slider, { target: { value: '1' } });
  expect(slider).toHaveAttribute('aria-valuetext', '14 h · 7');
  await user.click(screen.getByRole('button', { name: 'Add note' }));
  expect(await screen.findByRole('textbox', { name: 'Elapsed hours' })).toHaveValue('14');
  expect(screen.getByText(/Acidity .*pH · row 1/)).toBeVisible();
  await user.type(screen.getByRole('textbox', { name: 'New note' }), 'Foam');
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Foam')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({
    text: 'Foam',
    point: { data_source_id: 'probe', column_name: 'pH', row_index: 1 },
  });
  await user.keyboard('{Escape}');
  expect(await screen.findByRole('button', { name: 'Open note at 14 h' })).toBeVisible();
});

it('shows a viewer only the nearby notes on the inspected source clock', async () => {
  const user = userEvent.setup();
  await openPlot(
    ['probe', 'pump'],
    [
      {
        ...note,
        id: 'a',
        time_hours: 0.2,
        data_source_id: 'probe',
        column_name: 'pH',
        row_index: 2,
      },
      {
        ...note,
        id: 'b',
        time_hours: 0,
        data_source_id: 'pump',
        column_name: 'pH',
        row_index: 0,
        text: 'Other clock',
      },
      {
        ...note,
        id: 'c',
        time_hours: 15,
        data_source_id: 'probe',
        column_name: 'pH',
        row_index: 1,
        text: 'Later shift',
      },
    ],
    '',
    'viewer'
  );
  await user.click(
    (await screen.findAllByRole('button', { name: /Inspect reading for Acidity/ }))[0]
  );
  expect(await screen.findByText('Foam')).toBeVisible();
  expect(screen.getByText(/12 min later/)).toBeVisible();
  expect(screen.queryByText('Other clock')).toBeNull();
  expect(screen.queryByText('Later shift')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Add note' })).toBeNull();
});
