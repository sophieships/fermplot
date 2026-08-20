import { z } from 'zod';

// Primitive schemas for reuse
export const UuidSchema = z.string().uuid();
// Require timezone offset to prevent silent failures from mixed timezone/naive datetimes
export const DatetimeSchema = z.string().datetime({ offset: true });

export const QualitySchema = z.enum(['good', 'suspect', 'bad']);

export type Quality = z.infer<typeof QualitySchema>;
