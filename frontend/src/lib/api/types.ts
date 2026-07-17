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

export interface APIResponse<T = unknown> {
  data: T;
  status: number;
  headers: Headers;
}

export interface PaginatedResponse<T> {
  data: T[];
  pagination: {
    page: number;
    pageSize: number;
    total: number;
    totalPages: number;
  };
}

export interface ErrorResponse {
  error: {
    code: string;
    message: string;
    details?: unknown;
  };
  timestamp: string;
  path: string;
}
