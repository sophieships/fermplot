'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { useSessionCapabilities } from '@/hooks/use-session-capabilities';
import { reportExportsAPI } from '@/lib/api/endpoints/reports';
import { PUBLICATION_RENDER_OPTIONS } from '@/lib/validation/reports.schema';
import {
  OpenReportExportStateSchema,
  type ReportExportCreate,
} from '@/lib/validation/report-exports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { humanizeCode } from '@/lib/status';
import { isAPIError } from '@/lib/api/errors';
import { useReportCommand } from '../hooks/use-report-command';
import { isTransient, useOpenReportExport, useReportExport } from '../hooks/use-reports';
import { reportRefusal } from '../lib/report-refusals';

export function ReportExport({ publicationId, etag }: { publicationId: string; etag: string }) {
  const [format, setFormat] = useState<ReportExportCreate['format']>('pdf');
  const [requestedId, setRequestedId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const command = useReportCommand();
  const open = useOpenReportExport(publicationId);
  const exportId = requestedId ?? open.data ?? null;
  const query = useReportExport(exportId);
  const capabilities = useSessionCapabilities();
  const { principal, isSwitching } = useCurrentUser();
  const humanTechnician =
    !isSwitching &&
    principal?.principal_type === 'user' &&
    ['technician', 'scientist', 'admin'].includes(principal.active_workspace?.role ?? '') &&
    capabilities.data?.delegated === null;
  const lookupUnresolved = requestedId === null && open.data === undefined;
  const readRefused =
    !query.data &&
    isAPIError(query.error) &&
    query.error.status < 500 &&
    !isTransient(query.error);
  const waiting =
    exportId !== null &&
    !readRefused &&
    (!query.data || OpenReportExportStateSchema.safeParse(query.data.state).success);
  const permitted =
    humanTechnician &&
    !capabilities.isLoading &&
    !capabilities.error &&
    capabilities.enabled('reports');
  const output = !query.error && query.data?.state === 'succeeded' ? query.data.output : null;

  async function download() {
    if (!exportId || !output) return;
    setDownloadError(null);
    setDownloading(true);
    try {
      const file = await reportExportsAPI.content(exportId);
      const url = URL.createObjectURL(file.blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = output.filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      setDownloadError(reportRefusal(error));
    } finally {
      setDownloading(false);
    }
  }
  return (
    <section aria-label="Export edition" className="space-y-3 border-y py-4">
      <h2 className="font-medium">Export this frozen edition</h2>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">
          File format
          <select
            className="bg-background ml-2 rounded border px-3 py-2"
            value={format}
            disabled={command.busy || waiting}
            onChange={(event) => setFormat(event.target.value as ReportExportCreate['format'])}
          >
            <option value="pdf">PDF</option>
            <option value="html">HTML</option>
          </select>
        </label>
        <Button
          variant="outline"
          disabled={!permitted || lookupUnresolved || command.busy || waiting}
          onClick={async () => {
            const body = { format, renderer_profile: PUBLICATION_RENDER_OPTIONS.profile };
            const receipt = await command.run(['export', publicationId, etag, body], (key) =>
              reportExportsAPI.create(publicationId, body, key, etag)
            );
            if (receipt) {
              setRequestedId(receipt.result.id);
              setDownloadError(null);
            }
          }}
        >
          {command.busy ? 'Requesting…' : 'Request export'}
        </Button>
        {output ? (
          <Button variant="link" disabled={downloading} onClick={() => void download()}>
            {downloading ? 'Downloading…' : `Download ${query.data?.format.toUpperCase()}`}
          </Button>
        ) : null}
      </div>
      {!permitted ? (
        <p className="text-sm">
          Requesting an export requires a technician, scientist, or admin session.
        </p>
      ) : null}
      {command.error ? <p role="alert">{command.error}</p> : null}
      {command.receipt ? (
        <p className="text-muted-foreground text-xs">Export requested.</p>
      ) : null}
      {lookupUnresolved && open.error ? (
        <ReadRetry
          message="Open exports could not be read."
          label="Retry"
          fetching={open.isFetching}
          retry={() => void open.refetch()}
        />
      ) : null}
      {exportId && query.isPending ? <p role="status">Reading export status…</p> : null}
      {query.error ? (
        <ReadRetry
          message="Export status could not be read."
          label="Retry status"
          fetching={query.isFetching}
          retry={() => void query.refetch()}
        />
      ) : null}
      {query.data ? (
        <p role="status">
          Export {query.data.state}.
          {query.data.failure_code ? ` ${humanizeCode(query.data.failure_code)}.` : ''}
        </p>
      ) : null}
      {output ? (
        <div className="text-muted-foreground text-xs">
          <p className="break-all">
            {output.filename} · {output.byte_length} bytes
          </p>
          <details>
            <summary className="cursor-pointer">Checksum</summary>
            <p className="break-all font-mono">SHA-256 {output.sha256}</p>
          </details>
        </div>
      ) : null}
      {downloadError ? <p role="alert">{downloadError}</p> : null}
    </section>
  );
}

function ReadRetry({
  message,
  label,
  fetching,
  retry,
}: {
  message: string;
  label: string;
  fetching: boolean;
  retry: () => void;
}) {
  return (
    <div role="alert">
      <p>{message}</p>
      <Button variant="outline" disabled={fetching} onClick={retry}>
        {fetching ? 'Checking…' : label}
      </Button>
    </div>
  );
}
