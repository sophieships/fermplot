import { expect, it } from 'vitest';
import { SourceFileSplitReceiptSchema, SourceFileSplitSchema } from '../source-file-splits.schema';
import { SourceFileSeriesSchema } from '../source-files.schema';
import { seriesListing, splitOutcome, splitReceipt } from './source-file-fixtures';

it('reads the series a layout finds, the split receipt and each series it became', () => {
  expect(SourceFileSeriesSchema.parse(seriesListing(['R1', 'R2'])).series).toEqual([
    { label: 'R1', row_count: 100 },
    { label: 'R2', row_count: 100 },
  ]);
  expect(SourceFileSplitReceiptSchema.parse(splitReceipt).result.kind).toBe('source_file_split');

  const outcome = splitOutcome(['R1', 'R2'], { R2: 'layout_cell_invalid' });
  const parsed = SourceFileSplitSchema.parse(outcome);
  const read = parsed.series.map(({ series, status, failure }) => [series, status, failure?.code]);
  expect(read).toEqual([
    ['R1', 'completed', undefined],
    ['R2', 'failed', 'layout_cell_invalid'],
  ]);
  expect(parsed.failures).toEqual([{ code: 'layout_cell_invalid', count: 1, series: ['R2'] }]);
});
