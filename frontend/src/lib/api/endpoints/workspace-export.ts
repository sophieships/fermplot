import { apiClient, type BlobDownload } from '../client';
import type { paths } from '../generated/openapi';
import type { RequestConfig } from '../types';

const WORKSPACE_EXPORT_TIMEOUT_MS = 120_000;

type WorkspaceExportRoute = '/api/workspace-export' & keyof paths;
const WORKSPACE_EXPORT_ENDPOINT = ('/api/workspace-export' satisfies WorkspaceExportRoute).replace(
  /^\/api/,
  ''
);

export const workspaceExportAPI = {
  download: (config: Omit<RequestConfig, 'schema'> = {}): Promise<BlobDownload> =>
    apiClient.getBlob(WORKSPACE_EXPORT_ENDPOINT, {
      ...config,
      cache: 'no-store',
      timeout: config.timeout ?? WORKSPACE_EXPORT_TIMEOUT_MS,
    }),
};
