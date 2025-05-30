import { z } from 'zod';

export function safeParse<T>(
  schema: z.ZodSchema<T>,
  data: unknown,
  context?: string
): T | null {
  try {
    return schema.parse(data);
  } catch (error) {
    if (error instanceof z.ZodError) {
      console.error(`Validation error${context ? ` in ${context}` : ''}:`, {
        errors: error.errors,
        data,
      });
    }
    return null;
  }
}

export function parseWithDefault<T>(
  schema: z.ZodSchema<T>,
  data: unknown,
  defaultValue: T
): T {
  const result = safeParse(schema, data);
  return result ?? defaultValue;
}

export async function validateResponse<T>(
  response: Response,
  schema: z.ZodSchema<T>
): Promise<T> {
  if (!response.ok) {
    throw new Error(`API Error: ${response.status} ${response.statusText}`);
  }

  const data = await response.json();
  return schema.parse(data);
}