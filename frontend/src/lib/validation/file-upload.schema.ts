import { z } from 'zod';

const FileKindSchema = z.enum(['timeseries', 'assay']);

export type FileKind = z.infer<typeof FileKindSchema>;

export const FileKindInferenceSchema = z.object({ file_kind: FileKindSchema.nullable() });

export type FileKindInference = z.infer<typeof FileKindInferenceSchema>;

const NAIVE_TIME = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::(\d{2})(?:\.(\d{1,7}))?)?$/;
const NAIVE_TIME_FORMAT = 'Use YYYY-MM-DDTHH:MM, seconds optional, with no zone.';

function tick(text: string): string | null {
  const match = NAIVE_TIME.exec(text);
  if (!match) return null;
  const [, minute, second = '00', fraction = ''] = match;
  return `${minute}:${second}.${fraction.padEnd(7, '0')}`;
}

/** Start and End of an ambr station interval, both blank or both naive times with start first. */
export const AmbrIntervalSchema = z
  .object({ start: z.string().trim(), end: z.string().trim() })
  .superRefine(({ start, end }, ctx) => {
    if (!start && !end) return;
    const from = tick(start);
    const to = tick(end);
    const issue = (path: 'start' | 'end', message: string) =>
      ctx.addIssue({ code: 'custom', path: [path], message });
    if (from === null) issue('start', NAIVE_TIME_FORMAT);
    if (to === null) issue('end', NAIVE_TIME_FORMAT);
    if (from !== null && to !== null && from >= to) issue('end', 'End must be after Start.');
  })
  .transform(({ start, end }) => (start || end ? { start, end } : null));
