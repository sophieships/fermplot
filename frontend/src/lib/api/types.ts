import type { z } from 'zod';

export interface RequestConfig extends RequestInit {
  params?: Record<
    string,
    string | number | boolean | readonly (string | number | boolean)[] | undefined
  >;
  schema?: z.ZodSchema;
  timeout?: number;
  workspaceId?: string | null;
  retry?: {
    times?: number;
    delay?: number;
    shouldRetry?: (error: unknown, attempt: number) => boolean;
  };
}
