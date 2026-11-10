export const reportKeys = {
  list: (scopeKey: string) => ['reports', scopeKey] as const,
  detail: (scopeKey: string, id: string) => ['report', scopeKey, id] as const,
  publicationReview: (scopeKey: string, boardId: string) =>
    ['publication-review', scopeKey, boardId] as const,
};
