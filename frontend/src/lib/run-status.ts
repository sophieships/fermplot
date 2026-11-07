// Mirrors `backend/app/core/run_status.py`. Every run schema is `z.nativeEnum(RunStatus)`
// (`runs.schema.ts`): a status the backend writes but this enum lacks fails the parse and
// takes the whole response with it.
export enum RunStatus {
  DRAFT = 'draft',
  RUNNING = 'running',
  COMPLETED = 'completed',
  ARCHIVED = 'archived',
}
