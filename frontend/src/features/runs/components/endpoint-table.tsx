import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { RunDataResponse } from '@/lib/api/endpoints/runs';

export function EndpointTable({
  readings,
  truncated,
}: {
  readings: NonNullable<RunDataResponse['endpoints']>;
  truncated?: boolean;
}) {
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">Samples without a time</h3>
      {truncated && (
        <div role="status">
          Showing the first {readings.length} readings. Export assays for all readings.
        </div>
      )}
      <div className="max-h-96 overflow-auto rounded-md border">
        <Table aria-label="Samples without a time">
          <TableHeader>
            <TableRow>
              <TableHead>Sample or well</TableHead>
              <TableHead>Reading</TableHead>
              <TableHead className="text-right">As reported</TableHead>
              <TableHead>Unit</TableHead>
              <TableHead>File row</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {readings.map((row) => (
              <TableRow key={JSON.stringify([row.data_source_id, row.row_number, row.field])}>
                <TableCell>{row.sample_code}</TableCell>
                <TableCell>{row.name}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {row.value}
                  {row.quality !== 'good' && ' · ' + row.quality}
                </TableCell>
                <TableCell>{row.unit ?? '—'}</TableCell>
                <TableCell>{row.row_number}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </section>
  );
}
