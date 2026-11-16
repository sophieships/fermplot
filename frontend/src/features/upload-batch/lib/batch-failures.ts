import { sanitizeCsvCell } from '@/features/runs/lib/export';
import type { BatchFile } from '@/lib/validation/source-file-batches.schema';

const HEADER = ['file', 'status', 'code', 'message', 'row', 'column', 'cell'];

/** Each failed or skipped file with its reason, as a CSV a spreadsheet opens. */
export function failuresCsv(files: readonly BatchFile[]): string {
  const lines = files
    .filter((file) => file.reason !== null)
    .map(({ filename, status, reason }) =>
      [filename, status, reason?.code, reason?.message, reason?.row, reason?.column, reason?.cell]
        .map((cell) => sanitizeCsvCell(cell == null ? '' : String(cell)))
        .join(',')
    );
  return [HEADER.join(','), ...lines].join('\r\n');
}
