export enum RunStatus {
  PENDING = 'pending',
  RUNNING = 'running',
  COMPLETED = 'completed',
  FAILED = 'failed',
  ABORTED = 'aborted',
  // Every run schema is `z.nativeEnum(RunStatus)` (`runs.schema.ts`): a status the backend
  // writes but this enum lacks fails the parse and takes the whole response with it. `draft`
  // is the server default; `archived` is what DELETE /runs/{id} sets.
  DRAFT = 'draft',
  ARCHIVED = 'archived',
}
