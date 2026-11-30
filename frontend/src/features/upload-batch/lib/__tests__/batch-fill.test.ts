import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import type { runsAPI } from '@/lib/api/endpoints/runs';
import { csvPlaces, fillRows, parseCsv } from '../batch-fill';

const runs = vi.hoisted(() => ({ list: vi.fn<typeof runsAPI.list>() }));
const experiments = vi.hoisted(() => ({ list: vi.fn() }));
const design = vi.hoisted(() => ({ units: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/runs',
  () => ({ runsAPI: runs }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: experiments }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({ experimentDesignAPI: design }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiment-design')
    >
);

const RUN = runListItemFixture({ id: '44444444-4444-4444-8444-444444444444', name: 'F1' });
const STUDY = '55555555-5555-4555-8555-555555555555';
const TAG = `"experiment:${STUDY}:3"`;
const unit = (id: string, label: string) => ({ id, label, position: 1, retired_at: null });

beforeEach(() => {
  vi.clearAllMocks();
  const twins = [
    { ...RUN, id: STUDY, name: 'F2' },
    { ...RUN, name: 'F2' },
  ];
  runs.list.mockResolvedValue({ runs: [RUN, ...twins], total: 3, limit: 200, offset: 0 });
  experiments.list.mockResolvedValue({
    experiments: [
      { id: STUDY, name: 'Feed screen' },
      { id: RUN.id, name: 'Feed screen 2' },
    ],
    total: 2,
  });
  design.units.mockResolvedValue({
    data: {
      units: [
        unit('66666666-6666-4666-8666-666666666661', 'V1'),
        unit('66666666-6666-4666-8666-666666666662', 'V2'),
        unit('66666666-6666-4666-8666-666666666663', 'V2'),
      ],
      total: 3,
    },
    etag: TAG,
  });
});

describe('parseCsv', () => {
  it('reads quoted commas, doubled quotes, line breaks and CRLF records', () => {
    expect(parseCsv('a,"b, c","say ""hi"""\r\n"two\nlines",x\n')).toEqual([
      ['a', 'b, c', 'say "hi"'],
      ['two\nlines', 'x'],
    ]);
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
});

describe('csvPlaces', () => {
  it('resolves a run as the template does, and a run in a study to its one planned unit', async () => {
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
    expect(design.units).toHaveBeenCalledTimes(1);
  });
});
