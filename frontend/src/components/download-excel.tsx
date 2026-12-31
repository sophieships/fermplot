import { useState } from 'react';
import { useOmittedScale } from '@/components/scale-columns';
import { Button } from '@/components/ui/button';
import { apiClient, type BlobDownload } from '@/lib/api/client';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { downloadFile } from '@/lib/download';
import { getApiErrorMessage } from '@/lib/error-utils';
import { toast } from '@/lib/toast';

type ExcelSelection =
  | readonly string[]
  | RunComparisonResponse['request']
  | (() => Promise<BlobDownload>);

export function DownloadExcel({
  selection,
  disabled,
}: {
  selection: ExcelSelection;
  disabled?: boolean;
}) {
  const omitted = useOmittedScale();
  const [busy, setBusy] = useState(false);
  async function download() {
    setBusy(true);
    try {
      const file =
        typeof selection === 'function'
          ? await selection()
          : await apiClient.getBlob('/runs/export.xlsx', {
              method: 'POST',
              params: { omit_scale: omitted },
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(selection),
              cache: 'no-store',
              timeout: 300_000,
            });
      downloadFile(file.blob, file.filename ?? 'fermplot.xlsx');
      if (file.notice) toast.warning(file.notice, { duration: 12000 });
    } catch (error) {
      toast.error(`Could not download Excel. ${getApiErrorMessage(error)}`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Button
      size="sm"
      variant="secondary"
      disabled={disabled || busy}
      onClick={() => void download()}
    >
      {busy ? 'Preparing Excel…' : 'Download Excel'}
    </Button>
  );
}
