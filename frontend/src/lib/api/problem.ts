import { z } from 'zod';

const CodeDetailSchema = z.object({ code: z.string() });

export function problemDetail<T>(body: unknown, schema: z.ZodType<T>): T | null {
  const parsed = z.object({ detail: schema }).safeParse(body);
  return parsed.success ? parsed.data.detail : null;
}

export function problemCode(body: unknown): string | null {
  return problemDetail(body, CodeDetailSchema)?.code ?? null;
}

export const SHARED_REFUSALS: Readonly<Record<string, string>> = {
  rate_not_approved:
    'This rate fit, input basis and output unit are not currently approved. Reload the catalog and choose a reviewed rate.',
  rate_unit_incompatible:
    'The rate output unit does not match its reviewed relationship. Reload the catalog.',
  rate_unit_changed: 'The reviewed rate unit relationship changed. Reload the catalog.',
  rate_unit_invalid: 'The rate unit relationship is invalid. A catalog review is required.',
  rate_input_basis_not_approved: 'This rate input basis is not approved. Choose a reviewed basis.',
  log_unit_incompatible: 'The input unit is incompatible with the reviewed natural-log fit.',

  idempotency_key_mismatch:
    'This request no longer matches the one first sent. Start a new command.',
  precondition_required:
    'The required revision was not sent. Reload the current state and review it before trying again.',
  command_busy: 'Another command is still running. Try again in a moment.',
  inputs_changed: 'The data changed. Retry the save.',
  not_found: 'This resource is unavailable in this workspace.',
};
