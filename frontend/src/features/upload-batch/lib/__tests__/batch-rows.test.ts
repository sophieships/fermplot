import { describe, expect, it } from 'vitest';
import type { SplitPlace } from '@/features/upload/lib/layout-split';
import type { StagedSourceFile } from '@/lib/api/endpoints/source-files';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import { stagedFile } from '../../__tests__/batch-fixtures';
import {
  asksTimezone,
  type BatchRow,
  batchRequest,
  holdReason,
  placeForRun,
  rowProblems,
} from '../batch-rows';

const REVISION = '77777777-7777-4777-8777-777777777777';
const RUN = { id: '44444444-4444-4444-8444-444444444444', name: 'F1' };
const OTHER = { id: '44444444-4444-4444-8444-444444444445', name: 'F1' };
const UNIT = {
  experimentId: '55555555-5555-4555-8555-555555555555',
  unitId: '66666666-6666-4666-8666-666666666666',
  label: 'Study · U1',
  etag: '"experiment:5:3"',
};

function row(
  index: number,
  place: SplitPlace,
  duplicate: StagedSourceFile['duplicate'] = null,
  zone: string | null = null
) {
  const id = `11111111-1111-4111-8111-${String(index).padStart(12, '0')}`;
  return {
    file: stagedFile(id, `f${index}.csv`, duplicate),
    place,
    zone,
  } satisfies BatchRow;
}

describe('placeForRun', () => {
  const runs = new Map([
    ['F1', [RUN]],
    ['F2', [RUN, OTHER]],
  ]);

  it('takes the one run of that name, names a new run for none, and leaves several open', () => {
    expect(placeForRun('F1', runs)).toEqual({ kind: 'run', run: RUN });
    expect(placeForRun('F9', runs)).toEqual({ kind: 'new', name: 'F9' });
    expect(placeForRun('F2', runs)).toEqual({ kind: 'none' });
  });
});

describe('batch rows', () => {
  it('holds files with no destination and new runs another row names, never duplicates', () => {
    const rows = [
      row(1, { kind: 'none' }),
      row(2, { kind: 'new', name: 'F7' }),
      row(3, { kind: 'new', name: ' F7 ' }),
      row(4, { kind: 'run', run: RUN }),
      row(5, { kind: 'run', run: RUN }),
      row(6, { kind: 'none' }, 'ingested'),
    ];
    const problems = rowProblems(rows);

    expect(Object.fromEntries(problems)).toEqual({
      [rows[0].file.id]: 'Choose a destination.',
      [rows[1].file.id]: 'Another row names this new run. Give each run a different name.',
      [rows[2].file.id]: 'Another row names this new run. Give each run a different name.',
    });
    expect(holdReason(rows, problems)).toBe('1 file needs a destination.');
    const named = rows.slice(1);
    expect(holdReason(named, rowProblems(named))).toBe('2 files share a new run name.');
    expect(holdReason(rows.slice(3), rowProblems(rows.slice(3)))).toBeNull();
    expect(holdReason(rows.slice(5), rowProblems(rows.slice(5)))).toBe(
      'Every file is already ingested or staged.'
    );
  });

  it('sends each ingestible file in order with its zone and the tag of each study a unit is in', () => {
    const rows = [
      row(1, { kind: 'new', name: ' F7 ' }, null, 'Asia/Tokyo'),
      row(2, { kind: 'run', run: RUN }),
      row(3, { kind: 'unit', unit: UNIT }),
      row(4, { kind: 'none' }, 'staged'),
    ];

    expect(batchRequest(REVISION, rows, 'Europe/Berlin')).toEqual({
      source_profile_revision_id: REVISION,
      rows: [
        { source_file_id: rows[0].file.id, timezone: 'Asia/Tokyo', new_run_name: 'F7' },
        { source_file_id: rows[1].file.id, timezone: 'Europe/Berlin', run_id: RUN.id },
        {
          source_file_id: rows[2].file.id,
          timezone: 'Europe/Berlin',
          destination: { experiment_id: UNIT.experimentId, unit_id: UNIT.unitId },
        },
      ],
      experiment_etags: { [UNIT.experimentId]: UNIT.etag },
    });
  });

  const later = { ...UNIT, unitId: RUN.id, etag: '"experiment:5:4"' };

  it.each([
    ['older first', [UNIT, later]],
    ['newer first', [later, UNIT]],
  ])('refuses two revisions of one study, %s', (_, units) => {
    const rows = units.map((unit, index) => row(index, { kind: 'unit', unit }));
    const problems = rowProblems(rows);

    const changed = 'This study changed between choices. Choose its units again.';
    expect([...problems.values()]).toEqual([changed, changed]);
    expect(holdReason(rows, problems)).toBe('Fix the marked rows.');
    expect(() => batchRequest(REVISION, rows, null)).toThrow(changed);
  });

  it('sends two units of one study at one revision beside a unit of another study', () => {
    const other = { ...UNIT, experimentId: OTHER.id, unitId: OTHER.id, etag: '"experiment:4:9"' };
    const rows = [UNIT, { ...later, etag: UNIT.etag }, other].map((unit, index) =>
      row(index, { kind: 'unit', unit })
    );
    const skipped = row(3, { kind: 'unit', unit: later }, 'ingested');

    expect(holdReason([...rows, skipped], rowProblems([...rows, skipped]))).toBeNull();
    expect(batchRequest(REVISION, [...rows, skipped], null).experiment_etags).toEqual({
      [UNIT.experimentId]: UNIT.etag,
      [other.experimentId]: other.etag,
    });
  });

  it('asks for a zone only when the layout has a clock-time column', () => {
    const layout = (time: LayoutFields): LayoutFields => ({
      columns: [{ role: 'time', time }, { role: 'value' }],
    });
    expect(asksTimezone(layout({ kind: 'timestamp', format: 'iso8601' }))).toBe(true);
    expect(asksTimezone(layout({ kind: 'elapsed', unit: 'h' }))).toBe(false);
    expect(asksTimezone(layout({ kind: 'elapsed_hms' }))).toBe(false);
  });
});
