import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GridComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it } from 'vitest';
import { inTurn, stubApiFetch } from '@/__tests__/fetch-stub';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { renderApp } from '@/__tests__/test-app';
import type { Note } from '@/lib/api/endpoints/notes';
import { NotePins } from '../note-pins';
import { Notes } from '../notes';

const path = '/api/notes/{subject}/{subject_id}';
const note: Note = {
  id: 'n',
  run_id: 'run',
  run_name: 'Batch A',
  experiment_id: null,
  parent_id: null,
  principal_id: 'person',
  actor_name: 'Pat',
  created_at: '2026-05-01T00:00:00Z',
  edited_at: null,
  time_hours: 14,
  data_source_id: null,
  row_index: null,
  column_name: null,
  text: 'Foam <b>high</b> javascript:alert(1) https://example.org/log',
};

it('opens nearby notes together on the plotted axis and keeps a 200-note discussion bounded', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  api.on('get', path, [
    note,
    { ...note, id: 'other', text: 'Pump two', time_hours: 14.01 },
    ...Array.from({ length: 198 }, (_, i) => ({
      ...note,
      id: String(i),
      time_hours: null,
      text: `Sample ${i}`,
    })),
  ]);
  echarts.use([GridComponent, SVGRenderer]);
  const instance = echarts.init(null, null, {
    renderer: 'svg',
    ssr: true,
    width: 640,
    height: 300,
  });
  try {
    instance.setOption({
      xAxis: { type: 'value', min: 0, max: 24 },
      yAxis: { type: 'value' },
      series: [],
    });
    await renderApp(
      <Notes subject="run" id="run">
        <NotePins instance={instance} origins={[]} top={40} />
      </Notes>,
      { auth: { role: 'viewer' } }
    );
    await user.click(await screen.findByRole('button', { name: 'Open 2 notes near 14 h' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(dialog.getByText('Pump two')).toBeVisible();
    expect(dialog.getByText(/Foam <b>high<\/b>/)).toBeVisible();
    expect(dialog.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
      'https://example.org/log',
    ]);
    expect(dialog.queryByText('Reply')).toBeNull();
    await user.click(dialog.getByText('All notes'));
    expect(dialog.getAllByRole('article')).toHaveLength(12);
    await user.type(dialog.getByRole('searchbox'), 'pump');
    expect(dialog.getAllByRole('article')).toHaveLength(1);
    expect(dialog.getByText('Pump two')).toBeVisible();
  } finally {
    instance.dispose();
  }
});

it('pins an experiment discussion to a chosen run and lets a second member reply', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  const original = { ...note, experiment_id: 'study', text: 'Was the pump checked?' };
  const other = { ...original, id: 'peer', principal_id: 'other', text: 'Found a spare pump' };
  api.on('get', path, inTurn([], [original, other]));
  api.on('get', '/api/runs', ({ query }) => {
    const offset = Number(query.get('offset'));
    const run = offset ? runListItemFixture({ id: 'run', name: 'Batch A' }) : runListItemFixture();
    return { total: 2, offset, limit: 1, runs: [run] };
  });
  api.on('post', path, {
    receipt_id: 'receipt',
    committed_at: note.created_at,
    idempotency_key: 'key',
    operation: 'note.create',
    status_code: 200,
    result: { id: 'n' },
  });
  await renderApp(<Notes subject="experiment" id="study" />, { auth: { role: 'technician' } });
  await user.click(screen.getByRole('button', { name: 'Notes' }));
  await user.type(screen.getByRole('textbox', { name: 'New note' }), 'Was the pump checked?');
  await user.click(screen.getByRole('combobox', { name: 'Pin note' }));
  await user.click(await screen.findByRole('option', { name: 'Pin to time' }));
  await user.type(screen.getByRole('spinbutton'), '14');
  await user.click(await screen.findByText('Load more runs'));
  await user.click(screen.getByRole('combobox', { name: 'Run' }));
  await user.click(await screen.findByRole('option', { name: 'Batch A' }));
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Was the pump checked?')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({
    text: original.text,
    time_hours: 14,
    run_id: 'run',
  });
  const peer = within(screen.getAllByRole('article')[0]);
  expect(peer.queryByText('Edit')).toBeNull();
  expect(peer.getByRole('link', { name: 'Batch A' }).getAttribute('href')).toContain('/runs/run');
  await user.click(peer.getByText('Reply'));
  await user.type(screen.getByRole('textbox', { name: 'Reply' }), 'Yes');
  await user.click(screen.getByText('Post reply'));
  expect(api.lastRequest('post', path).body).toEqual({ text: 'Yes', parent_id: 'peer' });
});

it('sends the chosen source row when readings share an hour and shows the edited author entry', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  const point = { data_source_id: 'source', column_name: 'Glucose', row_index: 8 };
  const pinned = { ...note, ...point, text: 'Vial leaked', time_hours: 20 };
  const edited = { ...pinned, text: 'Check vial', edited_at: '2026-05-02T00:00:00Z' };
  const item = '/api/notes/{subject}/{subject_id}/{note_id}';
  const receipt = {
    receipt_id: 'receipt',
    committed_at: note.created_at,
    idempotency_key: 'key',
    operation: 'note.create',
    status_code: 200,
    result: { id: note.id },
  };
  api.on(
    'get',
    path,
    inTurn([], [], [pinned], [edited], [{ ...edited, text: null, time_hours: null }])
  );
  api.on('post', path, receipt);
  api.on('patch', item, receipt);
  api.on('delete', item, receipt);
  api.on('get', '/api/runs/{run_id}/curation-metrics', {
    metrics: [{ id: 'glucose', label: 'Glucose', count: 2 }],
  });
  api.on('get', '/api/data/normalized', {
    run_id: 'run',
    total: 2,
    measurements: [7, 8].map((row_index) => ({
      ...point,
      row_index,
      run_id: 'run',
      measurement_type_id: 'glucose',
      measurement_type_version: 1,
      variable_name: 'glucose',
      unit: 'g/L',
      unit_resolution: 'resolved' as const,
      time_hours: 20,
      ts_utc: null,
      value_numeric: 4,
      curated_value_numeric: 4,
      quality: 'good' as const,
      curated_quality: 'good' as const,
      validation_flags: null,
    })),
  });
  await renderApp(<Notes subject="run" id="run" />, { auth: { role: 'scientist' } });
  await user.click(await screen.findByRole('button', { name: 'Notes (0)' }));
  await user.type(screen.getByRole('textbox', { name: 'New note' }), pinned.text);
  async function choose(name: string, choice: RegExp) {
    await user.click(screen.getByRole('combobox', { name }));
    await user.click(await screen.findByRole('option', { name: choice }));
  }
  await choose('Pin note', /Pin to reading/);
  await user.type(screen.getByRole('spinbutton'), '20');
  await choose('Metric', /Glucose/);
  await choose('Reading', /row 8/);
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Vial leaked')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({ text: pinned.text, point });
  await user.click(screen.getByText('Edit'));
  const editor = screen.getByRole('textbox', { name: 'Edit note' });
  await user.clear(editor);
  await user.type(editor, edited.text);
  await user.click(screen.getByText('Save edit'));
  expect(await screen.findByText('edited')).toBeVisible();
  expect(api.lastRequest('patch', item).body).toEqual({ text: edited.text });
  await user.click(screen.getByText('Delete'));
  await user.click(screen.getByText('Delete permanently'));
  expect(await screen.findByText('No notes yet')).toBeVisible();
});
