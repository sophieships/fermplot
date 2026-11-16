import { expect, it } from 'vitest';
import { SourceFileInspectionSchema } from '../source-files.schema';
import { expectSnapshotVocabulary, fieldSchema } from './openapi-snapshot';
import {
  offlineTableInspection,
  readmeInspection,
  workbookInspection,
} from './source-file-fixtures';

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

it.each([
  ['question kind', ['proposal', 'questions', 'kind'], 'QuestionRead', 'kind'],
  ['sheet kind', ['sheets', 'kind'], 'SheetRead', 'kind'],
  ['unlikely sheet reason', ['sheets', 'unlikely'], 'SheetRead', 'unlikely'],
])('keeps the %s vocabulary the API writes', (_, path, schema, property) => {
  expectSnapshotVocabulary(fieldSchema(SourceFileInspectionSchema, ...path), { schema, property });
});
