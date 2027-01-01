import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GridComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it } from 'vitest';
import { deferredReply, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { runDataWireFixture, runDetailFixture, runListItemFixture } from '@/__tests__/fixtures/run';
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
  text: 'Foam <b>high</b> javascript:alert(1) (https://example.org/log).',
};

function createPlot() {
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
  return instance;
}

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
  const instance = createPlot();
  try {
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
  api.on('get', '/api/runs/{run_id}/data', runDataWireFixture());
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
  await user.type(screen.getByLabelText('Elapsed hours'), '14,5');
  await user.click(await screen.findByText('Load more runs'));
  await user.click(screen.getByRole('combobox', { name: 'Run' }));
  await user.click(await screen.findByRole('option', { name: 'Batch A' }));
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Was the pump checked?')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({
    text: original.text,
    time_hours: 14.5,
    run_id: 'run',
  });
  const peer = within(screen.getAllByRole('article')[0]);
  expect(peer.queryByText('Edit')).toBeNull();
  expect(peer.getByRole('link', { name: 'Batch A' }).getAttribute('href')).toContain('/runs/run');
  await user.click(peer.getByText('Reply'));
  expect(screen.getByRole('textbox', { name: 'Reply' })).toHaveFocus();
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
  const saving = deferredReply<typeof receipt>();
  api.on('patch', item, saving.promise);
  api.on('delete', item, receipt);
  api.on('get', '/api/runs/{run_id}/curation-metrics', {
    metrics: [{ id: 'glucose', label: 'Glucose', count: 2 }],
  });
  api.on('get', '/api/data/normalized', {
    run_id: 'run',
    total: 100,
    measurements: Array.from({ length: 100 }, (_, row_index) => ({
      ...point,
      row_index,
      run_id: 'run',
      measurement_type_id: 'glucose',
      measurement_type_version: 1,
      variable_name: 'glucose',
      unit: 'g/L',
      unit_resolution: 'resolved' as const,
      time_hours: row_index === 7 || row_index === 8 ? 20 : 19.6 + row_index / 300,
      ts_utc: null,
      value_numeric: 4,
      curated_value_numeric: 14.333333333333334,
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
  await user.type(screen.getByLabelText('Elapsed hours'), '20');
  await choose('Metric', /Glucose/);
  await user.click(screen.getByRole('combobox', { name: 'Reading' }));
  const options = await screen.findAllByRole('option');
  expect(options).toHaveLength(50);
  expect(options[0]).toHaveTextContent(/20.000 h .*14.33.*row 7$/);
  expect(options[1]).toHaveTextContent(/row 8$/);
  expect(options[1]).not.toHaveTextContent('333333333');
  await user.click(options[1]);
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Vial leaked')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({ text: pinned.text, point });
  await user.click(screen.getByText('Edit'));
  const editor = screen.getByRole('textbox', { name: 'Edit note' });
  await user.clear(editor);
  await user.type(editor, edited.text);
  await user.click(screen.getByText('Save edit'));
  expect(screen.getByText('Cancel')).toBeDisabled();
  saving.resolve(receipt);
  expect(await screen.findByText('edited')).toBeVisible();
  expect(api.lastRequest('patch', item).body).toEqual({ text: edited.text, edited_at: null });
  await user.click(screen.getByText('Delete'));
  expect(screen.getByText('Delete permanently')).toHaveFocus();
  await user.click(screen.getByText('Delete permanently'));
  expect(await screen.findByText('No notes yet')).toBeVisible();
});

it('moves a reading pin on the open plot when the run revision changes', async () => {
  const api = stubApiFetch();
  const point = { data_source_id: 'source', column_name: 'Glucose', row_index: 4 };
  const pinned = { ...note, ...point };
  api.on(
    'get',
    path,
    inTurn([pinned, { ...note, id: 'time', time_hours: 6 }], [{ ...pinned, time_hours: 16 }])
  );
  const instance = createPlot();
  const plot = (revision: string) => (
    <Notes subject="run" id="run" run={runDetailFixture({ id: 'run', data_revision: revision })}>
      <NotePins
        instance={instance}
        origins={[{ kind: 'source_cell', ...point }]}
        top={40}
        runClock={false}
      />
    </Notes>
  );
  try {
    const { rerender } = await renderApp(plot('1'));
    expect(await screen.findByRole('button', { name: 'Open note at 14 h' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Open note at 6 h' })).toBeNull();
    rerender(plot('2'));
    expect(await screen.findByRole('button', { name: 'Open note at 16 h' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Open note at 14 h' })).toBeNull();
  } finally {
    instance.dispose();
  }
});

it('keeps the draft and pin on Escape and recovers a lost receipt with the same key', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  api.on('get', path, []);
  api.on(
    'post',
    path,
    inTurn(
      () => {
        throw new TypeError('Lost connection');
      },
      {
        receipt_id: 'receipt',
        committed_at: note.created_at,
        idempotency_key: 'key',
        operation: 'note.create',
        status_code: 200,
        result: { id: note.id },
      }
    )
  );
  await renderApp(<Notes subject="run" id="run" />, { auth: { role: 'scientist' } });
  const open = async () => user.click(await screen.findByRole('button', { name: 'Notes (0)' }));
  await open();
  await user.type(screen.getByRole('textbox', { name: 'New note' }), 'Check foam');
  await user.click(screen.getByRole('combobox', { name: 'Pin note' }));
  await user.click(await screen.findByRole('option', { name: 'Pin to time' }));
  await user.type(screen.getByLabelText('Elapsed hours'), '14');
  await user.keyboard('{Escape}');
  await open();
  expect(screen.getByRole('textbox', { name: 'New note' })).toHaveValue('Check foam');
  expect(screen.getByLabelText('Elapsed hours')).toHaveValue('14');
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByRole('alert')).toHaveTextContent('Retry');
  const first = api.lastRequest('post', path);
  expect(first.headers.get('Idempotency-Key')).toBeTruthy();
  await user.keyboard('{Escape}');
  await open();
  await user.click(screen.getByText('Post note'));
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'New note' })).toHaveValue(''));
  const retry = api.lastRequest('post', path);
  expect(retry.headers.get('Idempotency-Key')).toBe(first.headers.get('Idempotency-Key'));
  expect(retry.body).toEqual({ text: 'Check foam', time_hours: 14 });
});

it('keeps the typed edit beside the current version and reports a deletion at the form', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  const item = '/api/notes/{subject}/{subject_id}/{note_id}';
  const newer = { ...note, text: 'Valve replaced', edited_at: '2026-06-02T11:00:00Z' };
  api.on(
    'get',
    path,
    inTurn([note], [note], [newer], [{ ...newer, text: null, time_hours: null }])
  );
  api.on(
    'patch',
    item,
    inTurn(refusal(409, { code: 'note_changed' }), refusal(404, { code: 'not_found' }))
  );
  await renderApp(<Notes subject="run" id="run" />, { auth: { role: 'admin' } });
  await user.click(await screen.findByRole('button', { name: 'Notes (1)' }));
  await user.click(screen.getByText('Edit'));
  const editor = screen.getByRole('textbox', { name: 'Edit note' });
  expect(editor).toHaveFocus();
  await user.clear(editor);
  await user.type(editor, 'Pump stopped');
  await user.click(screen.getByText('Save edit'));
  expect(await screen.findByText(newer.text)).toBeVisible();
  const thread = within(screen.getByRole('article'));
  expect(thread.getByRole('alert')).toHaveTextContent('Someone edited');
  expect(editor).toHaveValue('Pump stopped');
  await user.click(thread.getByText('Save edit'));
  expect(await thread.findByText('Note deleted')).toBeVisible();
  expect(api.lastRequest('patch', item).body).toEqual({
    edited_at: newer.edited_at,
    text: 'Pump stopped',
  });
  expect(thread.getByRole('alert')).toHaveTextContent('no longer available');
  await user.click(thread.getByText('Cancel'));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('No notes yet')).toBeVisible();
});

it('reports a missing reading and returns focus to the note on Cancel', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  api.on('get', path, [{ ...note, time_hours: null, column_name: 'Glucose', row_index: 8 }]);
  await renderApp(<Notes subject="run" id="run" />, { auth: { role: 'admin' } });
  await user.click(await screen.findByRole('button', { name: 'Notes (1)' }));
  expect(screen.getByText(/Reading no longer in the run/)).toBeVisible();
  await user.click(screen.getByText('Reply'));
  await user.click(screen.getByText('Cancel'));
  expect(document.activeElement?.closest('article')).toBe(screen.getByRole('article'));
  expect(document.activeElement).toHaveTextContent(/Glucose/);
});

it('explains when a pinned note was deleted between plotting and opening it', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  api.on('get', path, inTurn([note], [{ ...note, time_hours: null, text: null }]));
  const instance = createPlot();
  try {
    await renderApp(
      <Notes subject="run" id="run">
        <NotePins instance={instance} origins={[]} top={40} />
      </Notes>
    );
    await user.click(await screen.findByRole('button', { name: 'Open note at 14 h' }));
    expect(await screen.findByText('Pinned note no longer available')).toBeVisible();
    expect(screen.queryByText(/Foam/)).toBeNull();
  } finally {
    instance.dispose();
  }
});

it('leaves the unsent draft behind when switching to another run', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  api.on('get', path, []);
  const { rerender } = await renderApp(<Notes subject="run" id="first" />, {
    auth: { role: 'scientist' },
  });
  const open = async () => user.click(await screen.findByRole('button', { name: 'Notes (0)' }));
  await open();
  await user.type(screen.getByRole('textbox', { name: 'New note' }), 'Only for the first run');
  await user.click(screen.getByRole('combobox', { name: 'Pin note' }));
  await user.click(await screen.findByRole('option', { name: 'Pin to time' }));
  await user.type(screen.getByLabelText('Elapsed hours'), '14');
  await user.keyboard('{Escape}');
  rerender(<Notes subject="run" id="second" />);
  await open();
  expect(screen.getByRole('textbox', { name: 'New note' })).toHaveValue('');
  expect(screen.queryByLabelText('Elapsed hours')).toBeNull();
  expect(screen.getByRole('combobox', { name: 'Pin note' })).toHaveTextContent('No pin');
});
