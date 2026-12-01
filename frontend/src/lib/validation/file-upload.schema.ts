import { z } from 'zod';

const FileKindSchema = z.enum(['timeseries', 'assay']);

export type FileKind = z.infer<typeof FileKindSchema>;

export const FileKindInferenceSchema = z.object({ file_kind: FileKindSchema.nullable() });

export type FileKindInference = z.infer<typeof FileKindInferenceSchema>;
