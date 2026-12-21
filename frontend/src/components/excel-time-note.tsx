import type { SourceFilePreview } from '@/lib/api/endpoints/source-files';

export const EXCEL_TIME_GUIDANCE =
  'fermPlot rounds Excel dates to milliseconds. Export the timestamps as CSV or ISO-8601 text to keep the difference.';

export function ExcelTimeNote({
  rows,
  filename,
}: {
  rows?: NonNullable<SourceFilePreview['accounting']>['excel_time_rows'];
  filename?: string;
}) {
  if (!rows) return null;
  return (
    <p className="mt-2 text-sm">
      Rows {rows[0]} and {rows[1]}
      {filename && (
        <>
          {' '}
          in <strong className="break-all">{filename}</strong>
        </>
      )}{' '}
      have timestamps less than 1 millisecond apart. {EXCEL_TIME_GUIDANCE}
    </p>
  );
}
