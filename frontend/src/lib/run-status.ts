// Every run schema is `z.nativeEnum(RunStatus)`: a status the backend writes but this enum
// lacks fails the parse and takes the whole response with it.
export enum RunStatus {
  DRAFT = 'draft',
  RUNNING = 'running',
  COMPLETED = 'completed',
  ARCHIVED = 'archived',
}
