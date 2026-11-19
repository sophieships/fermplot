import { expect, it } from 'vitest';
import { SourceFileInspectionSchema, SourceFilePreviewSchema } from '../source-files.schema';
import { expectSnapshotVocabulary, fieldSchema } from './openapi-snapshot';
import {
  offlineTableInspection,
  readmeInspection,
  workbookInspection,
} from './source-file-fixtures';
import { PREVIEW_DIGEST } from './source-profile-fixtures';

it('reads a workbook inspection with its sheets, groups and table question', () => {
  const parsed = SourceFileInspectionSchema.parse(workbookInspection);

  expect(parsed.container).toEqual({ kind: 'workbook', sheet: 'Vessel 1', header_rows: 1 });
  expect(parsed.header_row).toBe(8);
  const sheets = parsed.sheets.map(({ name, kind, hidden, unlikely }) => [
    name,
    kind,
    hidden,
    unlikely,
  ]);
  expect(sheets).toEqual([
    ['Readme', 'worksheet', false, 'name'],
    ['Vessel 1', 'worksheet', false, null],
    ['Vessel 2', 'worksheet', true, null],
    ['Chart1', 'chart', false, null],
  ]);
  expect(parsed.groups).toEqual([['Vessel 1', 'Vessel 2']]);
  const [question] = parsed.proposal?.questions ?? [];
  expect(question.kind).toBe('table');
  expect(question.options.map((option) => option.table)).toEqual([
    { sheet: 'Vessel 1', header_row: 8 },
    { sheet: 'Vessel 1', header_row: 1 },
  ]);
});

it('reads a workbook inspected again from another table, and one refused', () => {
  expect(SourceFileInspectionSchema.parse(offlineTableInspection).proposal?.questions).toEqual([]);
  const refused = SourceFileInspectionSchema.parse(readmeInspection);
  expect([refused.container, refused.refusal?.code]).toEqual([null, 'layout_not_tabular']);
  expect(refused.sheets).toHaveLength(4);
});

it('reads the rows a preview leaves unread', () => {
  const accounting = {
    total_rows: 9,
    preamble_rows: 0,
    header_row: 1,
    units_row: 2,
    rows_read: 5,
    rows_excluded: 0,
    rows_unread: 2,
    blank_rows: 0,
    unread_row_numbers: [5, 8],
    unread_sample: [
      { row: 5, cells: ['', 'BC12_Feed', '', '400'] },
      { row: 8, cells: ['', 'BC12_Feed', '', '410'] },
    ],
    sheet: 'Sheet1',
  };
  const preview = { schema_version: 1, preview_digest: PREVIEW_DIGEST, series: [], refusal: null };

  const parsed = SourceFilePreviewSchema.parse({ ...preview, accounting });

  expect(parsed.accounting?.unread_row_numbers).toEqual([5, 8]);
  expect(parsed.accounting?.unread_sample.map((line) => line.row)).toEqual([5, 8]);
});

it.each([
  ['a repeated row', [5, 5]],
  ['rows out of file order', [8, 5]],
])('refuses unread sample rows with %s', (_, rows) => {
  const accounting = {
    total_rows: 9,
    preamble_rows: 0,
    header_row: 1,
    units_row: 2,
    rows_read: 5,
    rows_excluded: 0,
    rows_unread: 2,
    blank_rows: 0,
    unread_row_numbers: [5, 8],
    unread_sample: rows.map((row) => ({ row, cells: ['', 'BC12_Feed', '', '400'] })),
  };
  const preview = { schema_version: 1, preview_digest: PREVIEW_DIGEST, series: [], refusal: null };

  expect(SourceFilePreviewSchema.safeParse({ ...preview, accounting }).success).toBe(false);
});

it.each([
  ['question kind', ['proposal', 'questions', 'kind'], 'QuestionRead', 'kind'],
  ['sheet kind', ['sheets', 'kind'], 'SheetRead', 'kind'],
  ['unlikely sheet reason', ['sheets', 'unlikely'], 'SheetRead', 'unlikely'],
])('keeps the %s vocabulary the API writes', (_, path, schema, property) => {
  expectSnapshotVocabulary(fieldSchema(SourceFileInspectionSchema, ...path), { schema, property });
});
