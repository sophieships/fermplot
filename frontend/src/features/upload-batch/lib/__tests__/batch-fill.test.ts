import { describe, expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { plannedUnit, UNITS, unitPage } from '../../__tests__/batch-fixtures';
import { csvPlaces, fillRows, parseCsv } from '../batch-fill';

const RUN = runListItemFixture({ id: '44444444-4444-4444-8444-444444444444', name: 'F1' });
const STUDY = '55555555-5555-4555-8555-555555555555';
const TAG = `"experiment:${STUDY}:3"`;

describe('parseCsv', () => {
  it('reads quoted commas, doubled quotes, line breaks and CRLF records', () => {
    expect(parseCsv('a,"b, c","say ""hi"""\r\n"two\nlines",x\n')).toEqual([
      ['a', 'b, c', 'say "hi"'],
      ['two\nlines', 'x'],
    ]);
    expect(parseCsv('5" tube.csv,"",""" "\n')).toEqual([['5" tube.csv', '', '" ']]);
  });

  it('drops the spaces around a quoted field and keeps those inside it', () => {
    expect(parseCsv('a.csv, "F1" ,\t" x, y"\t\n')[0]).toEqual(['a.csv', 'F1 ', ' x, y\t']);
  });

  it.each([
    ['never closed', 'a.csv,F1\n"b.csv,F2\nc.csv,F3\n'],
    ['closed by the quote that opens a later cell', 'a.csv,F1\n"b.csv,F2\n"c.csv",F3\n'],
    ['opened after a space and never closed', 'a.csv,F1\nb.csv, "F2\nc.csv,F3\n'],
    ['followed by a second quoted text', 'a.csv,F1\nb.csv, "" "F2"\nc.csv,F3\n'],
    ['closed only by a doubled quote', 'a.csv,F1\nb.csv,"F2""\nc.csv,F3\n'],
  ])('names the record whose quote is %s', (_, csv) => {
    expect(parseCsv(csv)).toBe('Row 2 of the CSV has a missing or misplaced quote.');
  });
});

describe('fillRows', () => {
  it('reads file name, run and an optional study after an optional header', () => {
    const csv = '\uFEFFfile name,run,study\nF1_a.csv, F1 ,\n\nF2_b.csv,V1,Feed screen\n';
    expect(fillRows(csv)).toEqual([
      { file: 'F1_a.csv', run: 'F1', study: null },
      { file: 'F2_b.csv', run: 'V1', study: 'Feed screen' },
    ]);
    expect(fillRows('x.csv,R9')).toEqual([{ file: 'x.csv', run: 'R9', study: null }]);
  });

  it('says which row lacks a file name or a run, and refuses an empty CSV', () => {
    expect(fillRows('file name,run\nF1_a.csv,\n')).toBe(
      'Row 2 of the CSV needs a file name and a run.'
    );
    expect(fillRows('file name,run\n')).toBe('The CSV has no rows.');
  });

  it.each([
    ['F1 first', 'file name,run\na.csv,F1\nb.csv,F1\na.csv,F2\n'],
    ['F2 first', 'file name,run\na.csv,F2\nb.csv,F1\n a.csv ,F1\n'],
    ['the same run twice', 'file name,run\na.csv,F1\nb.csv,F1\na.csv,F1\n'],
  ])('names the rows that repeat a file, with %s', (_, csv) => {
    expect(fillRows(csv)).toBe('Rows 2, 4 of the CSV name the same file: a.csv.');
  });
});

describe('csvPlaces', () => {
  it('resolves a run as the template does, and a run in a study to its one planned unit', async () => {
    const api = stubApiFetch();
    const twins = [
      { ...RUN, id: STUDY, name: 'F2' },
      { ...RUN, name: 'F2' },
    ];
    api.on('get', '/api/runs', { runs: [RUN, ...twins], total: 3, limit: 200, offset: 0 });
    api.on('get', '/api/experiments', {
      experiments: [
        experimentFixture({ id: STUDY, name: 'Feed screen' }),
        experimentFixture({ id: RUN.id, name: 'Feed screen 2' }),
      ],
      total: 2,
      limit: 200,
      offset: 0,
    });
    const units = [
      plannedUnit('66666666-6666-4666-8666-666666666661', 'V1'),
      plannedUnit('66666666-6666-4666-8666-666666666662', 'V2'),
      plannedUnit('66666666-6666-4666-8666-666666666663', 'V2'),
    ];
    api.on('get', UNITS, unitPage(units, TAG));

    const places = await csvPlaces([
      { file: 'a.csv', run: 'F1', study: null },
      { file: 'b.csv', run: 'F9', study: null },
      { file: 'c.csv', run: 'F2', study: null },
      { file: 'd.csv', run: 'V1', study: 'Feed screen' },
      { file: 'e.csv', run: 'V2', study: 'Feed screen' },
      { file: 'f.csv', run: 'V1', study: 'Unknown' },
    ]);

    expect(Object.fromEntries(places)).toEqual({
      'a.csv': { kind: 'run', run: { id: '44444444-4444-4444-8444-444444444444', name: 'F1' } },
      'b.csv': { kind: 'new', name: 'F9' },
      'c.csv': { kind: 'none' },
      'd.csv': {
        kind: 'unit',
        unit: {
          experimentId: STUDY,
          unitId: '66666666-6666-4666-8666-666666666661',
          label: expect.stringContaining('V1'),
          etag: TAG,
        },
      },
      'e.csv': { kind: 'none' },
      'f.csv': { kind: 'none' },
    });
    expect(api.requestsTo('get', UNITS)).toHaveLength(1);
  });
});
