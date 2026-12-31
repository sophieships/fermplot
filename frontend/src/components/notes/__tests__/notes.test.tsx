import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { GridComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { expect, it } from 'vitest';
import { inTurn, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { Note } from '@/lib/api/endpoints/notes';
import { NotePins } from '../note-pins';
import { Notes } from '../notes';

const path = '/api/notes/{subject}/{subject_id}';
const note: Note = {
  id: 'n',
  run_id: 'run',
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

it('posts a time pin, reads it back and lets another author reply', async () => {
  const api = stubApiFetch();
  const user = userEvent.setup();
  const original = { ...note, principal_id: 'other', text: 'Was the pump checked?' };
  api.on('get', path, inTurn([], [original]));
  api.on('post', path, {
    receipt_id: 'receipt',
    committed_at: note.created_at,
    idempotency_key: 'key',
    operation: 'note.create',
    status_code: 200,
    result: { id: 'n' },
  });
  await renderApp(<Notes subject="run" id="run" />, { auth: { role: 'technician' } });
  await user.click(await screen.findByRole('button', { name: 'Notes (0)' }));
  await user.type(screen.getByRole('textbox', { name: 'New note' }), 'Was the pump checked?');
  await user.click(screen.getByRole('combobox', { name: 'Pin note' }));
  await user.click(await screen.findByRole('option', { name: 'Pin to time' }));
  await user.type(screen.getByRole('spinbutton'), '14');
  await user.click(screen.getByText('Post note'));
  expect(await screen.findByText('Was the pump checked?')).toBeVisible();
  expect(api.lastRequest('post', path).body).toEqual({ text: original.text, time_hours: 14 });
  expect(screen.queryByText('Edit')).toBeNull();
  await user.click(screen.getByText('Reply'));
  await user.type(screen.getByRole('textbox', { name: 'Reply' }), 'Yes');
  await user.click(screen.getByText('Post reply'));
  expect(api.lastRequest('post', path).body).toEqual({ text: 'Yes', parent_id: 'n' });
});
