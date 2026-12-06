import { useMemo } from 'react';
import { Card, CardAction, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import type { DataRevision } from '@/lib/validation/common.schema';
import { WITHDRAWAL_KIND_LABELS } from '../lib/withdrawal-kind';
import { AssayCorrectionDialog } from './assay-correction-dialog';

interface SamplesTableProps {
  runId: string;
  dataRevision?: DataRevision;
  samples: SampleRead[];
  canCorrect: boolean;
  onCorrected: (revision: DataRevision) => void;
}

function storageDisplay(storage: SampleRead['storage_condition']): string {
  if (!storage) return '—';
  if ('label' in storage) return storage.label;
  return `${storage.temperature_c} °C (${storage.origin === 'measured' ? 'Measured' : 'Lab preset'})`;
}

export function SamplesTable({
  runId,
  dataRevision,
  samples,
  canCorrect,
  onCorrected,
}: SamplesTableProps) {
  const ordered = useMemo(
    () =>
      samples.toSorted(
        (a, b) =>
          (a.sample_time_hours ?? Infinity) - (b.sample_time_hours ?? Infinity) ||
          a.sample_code.localeCompare(b.sample_code)
      ),
    [samples]
  );

  return (
    <Card>
      <CardHeader>
        <CardTitle>Samples</CardTitle>
        <CardAction>
          <AssayCorrectionDialog
            runId={runId}
            dataRevision={dataRevision}
            target={{ samples: ordered }}
            canCorrect={canCorrect}
            onCorrected={onCorrected}
          />
        </CardAction>
      </CardHeader>
      <CardContent>
        <Table aria-label="Samples">
          <TableHeader>
            <TableRow>
              <TableHead>Sample</TableHead>
              <TableHead>Time (h)</TableHead>
              <TableHead>Withdrawal kind</TableHead>
              <TableHead>Origin</TableHead>
              <TableHead>Storage</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {ordered.map((sample) => (
              <TableRow key={sample.id}>
                <TableCell className="font-medium">{sample.sample_code}</TableCell>
                <TableCell>{sample.sample_time_hours ?? '—'}</TableCell>
                <TableCell>{WITHDRAWAL_KIND_LABELS[sample.withdrawal_kind]}</TableCell>
                <TableCell>
                  {sample.kind_origin.kind === 'default_rule'
                    ? 'Default'
                    : sample.kind_origin.actor}
                </TableCell>
                <TableCell>{storageDisplay(sample.storage_condition)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}
