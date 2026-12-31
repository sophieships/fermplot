// @vitest-environment happy-dom
import { assert, describe, expect, it } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import { generateTestRun } from '@/__tests__/test-utils';
import { processStatusMeta, runStatusMeta } from '@/lib/status';
import { exportRuns } from '../run-export';

describe('run export', () => {
  const seedTrain = { runs: [], links: [] };
  it('writes escaped CSV cells while preserving numbers and neutralizing formulas', async () => {
    const cases = [
      ['a,b', '"a,b"'],
      ['a"b', '"a""b"'],
      ['a\nb', '"a\nb"'],
      ['a\rb', '"a\rb"'],
      ['a,"b"\nc', '"a,""b""\nc"'],
      ["=cmd|'/c calc'!A1", "'=cmd|'/c calc'!A1"],
      ['+1+1', "'+1+1"],
      ['-2+3', "'-2+3"],
      ['@SUM(A1)', "'@SUM(A1)"],
      ['\tSUM(A1)', "'\tSUM(A1)"],
      ['\rSUM(A1)', '"\'\rSUM(A1)"'],
      ['  =1+1', "'  =1+1"],
      ['=A1,B2', '"\'=A1,B2"'],
      ['="a"', '"\'=""a"""'],
      ['-1,000', '"\'-1,000"'],
      ['-inf', "'-inf"],
      ...['BPR-2024-001', 'completed', '-5', '+1.5', '-1e-3'].map((value) => [value, value]),
    ];
    const runs = cases.map(([name]) =>
      generateTestRun({
        name,
        startTime: undefined,
        endTime: undefined,
        createdAt: undefined,
        experimentId: undefined,
      })
    );

    runs.push(generateTestRun({ name: 'Dated run' }));
    const downloads = captureDownloads();
    await exportRuns(runs, { format: 'csv', seedTrain });

    expect(downloads).toHaveLength(1);
    const [{ source: blob, filename }] = downloads;
    assert(blob instanceof Blob);
    expect(blob.type).toBe('text/csv');
    expect(await blob.text()).toBe(
      [
        'Name,Status,Start Time,End Time,Created At,Experiment ID,Experiment,Strain,Medium,Run time zone,Applied filters',
        ...cases.map(([, escaped]) => `${escaped},completed,,,,,,,,,`),
        'Dated run,completed,2024-01-15T08:00:00.000Z,2024-01-22T20:30:00.000Z,2024-01-14T10:00:00.000Z,test-exp-1,,,,,',
      ].join('\n')
    );
    expect(filename).toMatch(/^bioprocess-runs-\d{4}-\d{2}-\d{2}\.csv$/);
  });

  it('downloads JSON with run dates, timezone and experiment identity', async () => {
    const downloads = captureDownloads();
    await exportRuns([generateTestRun({ name: 'Run A', timezone: 'Europe/Zurich' })], {
      format: 'json',
      seedTrain,
    });
    expect(downloads).toHaveLength(1);
    const [{ source: blob, filename }] = downloads;
    assert(blob instanceof Blob);
    expect(blob.type).toBe('application/json');
    expect(JSON.parse(await blob.text())).toEqual([
      {
        name: 'Run A',
        status: 'completed',
        startTime: '2024-01-15T08:00:00.000Z',
        endTime: '2024-01-22T20:30:00.000Z',
        createdAt: '2024-01-14T10:00:00.000Z',
        experimentId: 'test-exp-1',
        timezone: 'Europe/Zurich',
      },
    ]);
    expect(filename).toMatch(/\.json$/);
  });

  it('refuses an empty export before creating a download', async () => {
    const downloads = captureDownloads();
    await expect(exportRuns([], { format: 'csv', seedTrain })).rejects.toThrow('No runs to export');
    expect(downloads).toEqual([]);
  });
});

it('humanizes unrecognized states and keeps completed process aliases readable', () => {
  expect(runStatusMeta('unknown').label).toBe('Unknown');
  expect(
    ['completed', 'applied', 'failed', 'reversed', 'processing', 'needs_review'].map(
      (status) => processStatusMeta(status).label
    )
  ).toEqual(['Completed', 'Completed', 'Failed', 'Reversed', 'Processing', 'Needs review']);
});
