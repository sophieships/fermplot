import { z } from 'zod';

const CodeDetailSchema = z.object({ code: z.string() });

export function problemDetail<S extends z.ZodTypeAny>(
  body: unknown,
  schema: S
): z.output<S> | null {
  const parsed = z.object({ detail: schema }).safeParse(body);
  return parsed.success ? parsed.data.detail : null;
}

export function problemCode(body: unknown): string | null {
  return problemDetail(body, CodeDetailSchema)?.code ?? null;
}

export const SHARED_REFUSALS: Readonly<Record<string, string>> = {
  idempotency_key_mismatch:
    'This request no longer matches the one first sent. Start a new command.',
  precondition_required:
    'The required revision was not sent. Reload the current state and review it before trying again.',
  command_busy: 'Another command is still running. Try again in a moment.',
  not_found: 'This resource is unavailable in this workspace.',
};
