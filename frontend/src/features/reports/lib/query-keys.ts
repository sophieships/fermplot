import type { ReportExportState } from '@/lib/validation/report-exports.schema';

export const reportKeys = {
  list: (scopeKey: string) => ['reports', scopeKey] as const,
  detail: (scopeKey: string, id: string) => ['report', scopeKey, id] as const,
  publicationReview: (scopeKey: string, boardId: string) =>
    ['publication-review', scopeKey, boardId] as const,
  export: (scopeKey: string, id: string | null) => ['report-export', scopeKey, id] as const,
  exports: (scopeKey: string, publicationId: string, states: readonly ReportExportState[]) =>
    ['report-exports', scopeKey, publicationId, states] as const,
};
