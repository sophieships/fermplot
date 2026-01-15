import type { z } from 'zod';

export function safeParse<T>(schema: z.ZodSchema<T>, data: unknown, context?: string): T | null {
  try {
    const result = schema.safeParse(data);
    if (result.success) return result.data;

    console.error(`Validation error${context ? ` in ${context}` : ''}:`, {
      errors: result.error.errors,
      data,
    });
    return null;
  } catch {
    return null;
  }
}

export function parseWithDefault<T>(schema: z.ZodSchema<T>, data: unknown, defaultValue: T): T {
  return safeParse(schema, data) ?? defaultValue;
}

export async function validateResponse<T>(response: Response, schema: z.ZodSchema<T>): Promise<T> {
  if (!response.ok) {
    throw new Error(`API Error: ${response.status} ${response.statusText}`);
  }
  const data = await response.json();
  return schema.parse(data);
}
