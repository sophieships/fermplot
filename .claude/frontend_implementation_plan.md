# Frontend Implementation Plan

This plan provides detailed, actionable steps for implementing frontend best practices in the FermPlot redesign project. Each section includes precise implementation steps, code examples, and file structures.

Follow these general steps to implement each of the frontend best practices:

1. **Start Implementation**
   - Begin with Phase 1: Error Boundaries (highest priority for production stability)
   - Follow the detailed steps for each implementation
   - Test each feature thoroughly before moving to the next

2. **Create Feature Branches**
   ```bash
   git checkout -b feat/error-boundaries
   # Implement error boundaries following the steps above
   # Test thoroughly
   # Create PR when complete
   ```

3. **Track Progress**
   - Use the todo list to track implementation progress
   - Update documentation as features are implemented
   - Run tests after each major implementation

4. **Code Review Checklist**
   - [ ] Types are properly defined (no `any`)
   - [ ] Error boundaries are in place
   - [ ] Data is validated at boundaries
   - [ ] Components follow naming conventions
   - [ ] Tests are written and passing
   - [ ] Performance is monitored for heavy components

5. **Commit and Push**
   - Commit your changes with a descriptive message
   - Push your branch to the remote repository
   - Create a pull request for review

Keep track of your progress by updating the todo list. We should be able to see the progress of the implementation and what the next steps are by looking at the todo list.

## 1. Error Boundaries Implementation

### Goal
Implement error boundaries at feature and route levels to prevent cascade failures and improve user experience.

### Implementation Steps

1. **Create Base Error Boundary Component**
   ```bash
   touch src/components/error-boundary.tsx
   ```
   
   ```typescript
   // src/components/error-boundary.tsx
   import { Component, ErrorInfo, ReactNode } from 'react';
   import { Button } from '@/components/ui/button';
   import { Card } from '@/components/ui/card';
   
   interface Props {
     children: ReactNode;
     fallback?: ReactNode;
     onError?: (error: Error, errorInfo: ErrorInfo) => void;
   }
   
   interface State {
     hasError: boolean;
     error: Error | null;
   }
   
   export class ErrorBoundary extends Component<Props, State> {
     constructor(props: Props) {
       super(props);
       this.state = { hasError: false, error: null };
     }
   
     static getDerivedStateFromError(error: Error): State {
       return { hasError: true, error };
     }
   
     componentDidCatch(error: Error, errorInfo: ErrorInfo) {
       console.error('ErrorBoundary caught:', error, errorInfo);
       this.props.onError?.(error, errorInfo);
     }
   
     render() {
       if (this.state.hasError) {
         if (this.props.fallback) {
           return this.props.fallback;
         }
   
         return (
           <Card className="p-6 m-4">
             <h2 className="text-lg font-semibold mb-2">Something went wrong</h2>
             <p className="text-muted-foreground mb-4">
               We encountered an unexpected error. Please try refreshing the page.
             </p>
             <Button onClick={() => window.location.reload()}>
               Refresh Page
             </Button>
           </Card>
         );
       }
   
       return this.props.children;
     }
   }
   ```

2. **Add Route-Level Error Handling**
   ```bash
   touch src/app/(dashboard)/error.tsx
   touch src/app/(dashboard)/analytics/error.tsx
   ```
   
   ```typescript
   // src/app/(dashboard)/error.tsx
   'use client';
   
   import { useEffect } from 'react';
   import { Button } from '@/components/ui/button';
   
   export default function Error({
     error,
     reset,
   }: {
     error: Error & { digest?: string };
     reset: () => void;
   }) {
     useEffect(() => {
       // Log error to error reporting service
       console.error('Route error:', error);
     }, [error]);
   
     return (
       <div className="flex h-[50vh] flex-col items-center justify-center gap-4">
         <h2 className="text-2xl font-semibold">Something went wrong!</h2>
         <p className="text-muted-foreground">
           Error: {error.message || 'An unexpected error occurred'}
         </p>
         <Button onClick={reset}>Try again</Button>
       </div>
     );
   }
   ```

3. **Wrap Features with Error Boundaries**
   ```typescript
   // src/features/analytics/analytics-view.tsx
   import { ErrorBoundary } from '@/components/error-boundary';
   import { AnalyticsErrorFallback } from './components/analytics-error-fallback';
   
   export function AnalyticsView() {
     return (
       <ErrorBoundary fallback={<AnalyticsErrorFallback />}>
         <div className="space-y-8">
           {/* Existing content */}
         </div>
       </ErrorBoundary>
     );
   }
   ```

4. **Create Feature-Specific Error Fallbacks**
   ```bash
   touch src/features/analytics/components/analytics-error-fallback.tsx
   ```
   
   ```typescript
   // src/features/analytics/components/analytics-error-fallback.tsx
   import { AlertCircle } from 'lucide-react';
   import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert';
   import { Button } from '@/components/ui/button';
   
   export function AnalyticsErrorFallback() {
     return (
       <Alert variant="destructive">
         <AlertCircle className="h-4 w-4" />
         <AlertTitle>Analytics Error</AlertTitle>
         <AlertDescription>
           Failed to load analytics data. Please check your connection and try again.
         </AlertDescription>
         <Button 
           variant="outline" 
           size="sm" 
           onClick={() => window.location.reload()}
           className="mt-4"
         >
           Reload Analytics
         </Button>
       </Alert>
     );
   }
   ```

## 2. Data Validation with Zod

### Goal
Implement runtime data validation for all external data sources using Zod schemas.

### Implementation Steps

1. **Install Zod**
   ```bash
   npm install zod
   ```

2. **Create Validation Directory Structure**
   ```bash
   mkdir -p src/lib/validation
   touch src/lib/validation/index.ts
   ```

3. **Define Core Schemas**
   ```bash
   touch src/lib/validation/bioprocess.schema.ts
   touch src/lib/validation/measurement.schema.ts
   touch src/lib/validation/common.schema.ts
   ```
   
   ```typescript
   // src/lib/validation/common.schema.ts
   import { z } from 'zod';
   
   // Common schemas used across the application
   export const DateRangeSchema = z.object({
     start: z.string().datetime(),
     end: z.string().datetime(),
   });
   
   export const PaginationSchema = z.object({
     page: z.number().int().positive(),
     pageSize: z.number().int().positive().max(100),
     total: z.number().int().nonnegative(),
   });
   
   export const QualitySchema = z.enum(['good', 'suspect', 'bad']);
   
   // Batch ID pattern: BATCH-YYYY-NNN
   export const BatchIdSchema = z.string().regex(
     /^BATCH-\d{4}-\d{3}$/,
     'Invalid batch ID format. Expected: BATCH-YYYY-NNN'
   );
   ```
   
   ```typescript
   // src/lib/validation/measurement.schema.ts
   import { z } from 'zod';
   import { QualitySchema } from './common.schema';
   
   export const MeasurementUnitSchema = z.enum([
     'g/L',
     'OD600',
     'pH',
     '°C',
     'rpm',
     'L/min',
     '%',
   ]);
   
   export const MeasurementSchema = z.object({
     id: z.string().uuid(),
     timestamp: z.string().datetime(),
     value: z.number().finite(),
     unit: MeasurementUnitSchema,
     quality: QualitySchema,
     sensorId: z.string().optional(),
     notes: z.string().max(500).optional(),
   });
   
   export const MeasurementArraySchema = z.array(MeasurementSchema);
   
   export type Measurement = z.infer<typeof MeasurementSchema>;
   export type MeasurementUnit = z.infer<typeof MeasurementUnitSchema>;
   ```
   
   ```typescript
   // src/lib/validation/bioprocess.schema.ts
   import { z } from 'zod';
   import { BatchIdSchema } from './common.schema';
   import { MeasurementArraySchema } from './measurement.schema';
   
   export const BioreactorTypeSchema = z.enum([
     'stirred-tank',
     'airlift',
     'bubble-column',
     'membrane',
   ]);
   
   export const ProcessPhaseSchema = z.enum([
     'inoculation',
     'growth',
     'production',
     'harvest',
     'complete',
   ]);
   
   export const BioprocessMetadataSchema = z.object({
     organism: z.string(),
     productName: z.string(),
     targetProduct: z.string(),
     mediaType: z.string(),
     temperature: z.number().min(0).max(100),
     pH: z.number().min(0).max(14),
     dissolvedOxygen: z.number().min(0).max(100),
   });
   
   export const BioprocessBatchSchema = z.object({
     id: BatchIdSchema,
     name: z.string().min(1).max(100),
     description: z.string().max(500).optional(),
     bioreactorType: BioreactorTypeSchema,
     phase: ProcessPhaseSchema,
     startDate: z.string().datetime(),
     endDate: z.string().datetime().optional(),
     metadata: BioprocessMetadataSchema,
     measurements: MeasurementArraySchema,
     createdAt: z.string().datetime(),
     updatedAt: z.string().datetime(),
   });
   
   export const BioprocessRowSchema = z.object({
     id: BatchIdSchema,
     name: z.string(),
     phase: ProcessPhaseSchema,
     startDate: z.string().datetime(),
     duration: z.string(),
     yield: z.number(),
     temperature: z.number(),
     pH: z.number(),
     dissolvedOxygen: z.number(),
     viability: z.number(),
     status: z.enum(['active', 'complete', 'failed']),
   });
   
   export type BioprocessBatch = z.infer<typeof BioprocessBatchSchema>;
   export type BioprocessRow = z.infer<typeof BioprocessRowSchema>;
   export type ProcessPhase = z.infer<typeof ProcessPhaseSchema>;
   ```

4. **Create Validation Utilities**
   ```bash
   touch src/lib/validation/utils.ts
   ```
   
   ```typescript
   // src/lib/validation/utils.ts
   import { z } from 'zod';
   
   /**
    * Safely parse data with Zod schema
    * Returns parsed data or null with console error
    */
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
   
   /**
    * Parse with default value fallback
    */
   export function parseWithDefault<T>(
     schema: z.ZodSchema<T>,
     data: unknown,
     defaultValue: T
   ): T {
     const result = safeParse(schema, data);
     return result ?? defaultValue;
   }
   
   /**
    * Validate and transform API response
    */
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
   ```

5. **Update Data Loading Functions**
   ```typescript
   // src/features/analytics/lib/data.ts
   import { BioprocessRowSchema } from '@/lib/validation/bioprocess.schema';
   import { z } from 'zod';
   
   const BioprocessDataArraySchema = z.array(BioprocessRowSchema);
   
   export async function getBioprocessData() {
     try {
       // For demo purposes, we'll validate the static data
       const response = await fetch('/api/bioprocess-data');
       const rawData = await response.json();
       
       // Validate the data
       const validatedData = BioprocessDataArraySchema.parse(rawData);
       
       return validatedData;
     } catch (error) {
       if (error instanceof z.ZodError) {
         console.error('Invalid bioprocess data format:', error.errors);
         // Could return empty array or throw depending on requirements
         return [];
       }
       throw error;
     }
   }
   ```

## 3. API Layer Architecture

### Goal
Create a centralized, type-safe API client with automatic error handling and retries.

### Implementation Steps

1. **Create API Directory Structure**
   ```bash
   mkdir -p src/lib/api/endpoints
   touch src/lib/api/client.ts
   touch src/lib/api/errors.ts
   touch src/lib/api/types.ts
   touch src/lib/api/index.ts
   ```

2. **Define API Errors**
   ```typescript
   // src/lib/api/errors.ts
   export class APIError extends Error {
     constructor(
       public status: number,
       public statusText: string,
       public body?: unknown
     ) {
       super(`API Error: ${status} ${statusText}`);
       this.name = 'APIError';
     }
   }
   
   export class ValidationError extends Error {
     constructor(message: string, public errors: unknown) {
       super(message);
       this.name = 'ValidationError';
     }
   }
   
   export class NetworkError extends Error {
     constructor(message: string, public cause?: unknown) {
       super(message);
       this.name = 'NetworkError';
     }
   }
   
   export function isAPIError(error: unknown): error is APIError {
     return error instanceof APIError;
   }
   ```

3. **Create Base API Client**
   ```typescript
   // src/lib/api/client.ts
   import { z } from 'zod';
   import { APIError, NetworkError, ValidationError } from './errors';
   
   interface RequestConfig extends RequestInit {
     params?: Record<string, string | number | boolean>;
     schema?: z.ZodSchema;
     retry?: {
       times?: number;
       delay?: number;
       shouldRetry?: (error: unknown, attempt: number) => boolean;
     };
   }
   
   class APIClient {
     private baseURL: string;
     private defaultHeaders: HeadersInit;
   
     constructor(baseURL?: string) {
       this.baseURL = baseURL || process.env.NEXT_PUBLIC_API_URL || '/api';
       this.defaultHeaders = {
         'Content-Type': 'application/json',
       };
     }
   
     private buildURL(endpoint: string, params?: Record<string, string | number | boolean>): string {
       const url = new URL(`${this.baseURL}${endpoint}`, window.location.origin);
       
       if (params) {
         Object.entries(params).forEach(([key, value]) => {
           url.searchParams.append(key, String(value));
         });
       }
       
       return url.toString();
     }
   
     private async attemptRequest(url: string, config: RequestInit): Promise<Response> {
       try {
         const response = await fetch(url, {
           ...config,
           headers: {
             ...this.defaultHeaders,
             ...config.headers,
           },
         });
         
         if (!response.ok) {
           const body = await response.text();
           let parsedBody: unknown;
           
           try {
             parsedBody = JSON.parse(body);
           } catch {
             parsedBody = body;
           }
           
           throw new APIError(response.status, response.statusText, parsedBody);
         }
         
         return response;
       } catch (error) {
         if (error instanceof APIError) {
           throw error;
         }
         
         throw new NetworkError('Network request failed', error);
       }
     }
   
     async request<T = unknown>(
       endpoint: string,
       config: RequestConfig = {}
     ): Promise<T> {
       const { params, schema, retry = {}, ...fetchConfig } = config;
       const url = this.buildURL(endpoint, params);
       
       const {
         times = 3,
         delay = 1000,
         shouldRetry = (error, attempt) => {
           if (error instanceof APIError) {
             return error.status >= 500 && attempt < times;
           }
           return error instanceof NetworkError && attempt < times;
         },
       } = retry;
       
       let lastError: unknown;
       
       for (let attempt = 0; attempt < times; attempt++) {
         try {
           if (attempt > 0) {
             await new Promise(resolve => setTimeout(resolve, delay * attempt));
           }
           
           const response = await this.attemptRequest(url, fetchConfig);
           const data = await response.json();
           
           if (schema) {
             try {
               return schema.parse(data) as T;
             } catch (error) {
               throw new ValidationError('Response validation failed', error);
             }
           }
           
           return data as T;
         } catch (error) {
           lastError = error;
           
           if (!shouldRetry(error, attempt + 1)) {
             throw error;
           }
         }
       }
       
       throw lastError;
     }
   
     // Convenience methods
     get<T = unknown>(endpoint: string, config?: RequestConfig): Promise<T> {
       return this.request<T>(endpoint, { ...config, method: 'GET' });
     }
   
     post<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
       return this.request<T>(endpoint, {
         ...config,
         method: 'POST',
         body: body ? JSON.stringify(body) : undefined,
       });
     }
   
     put<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
       return this.request<T>(endpoint, {
         ...config,
         method: 'PUT',
         body: body ? JSON.stringify(body) : undefined,
       });
     }
   
     patch<T = unknown>(endpoint: string, body?: unknown, config?: RequestConfig): Promise<T> {
       return this.request<T>(endpoint, {
         ...config,
         method: 'PATCH',
         body: body ? JSON.stringify(body) : undefined,
       });
     }
   
     delete<T = unknown>(endpoint: string, config?: RequestConfig): Promise<T> {
       return this.request<T>(endpoint, { ...config, method: 'DELETE' });
     }
   }
   
   export const apiClient = new APIClient();
   ```

4. **Create Endpoint Functions**
   ```bash
   touch src/lib/api/endpoints/bioprocess.ts
   touch src/lib/api/endpoints/analytics.ts
   ```
   
   ```typescript
   // src/lib/api/endpoints/bioprocess.ts
   import { apiClient } from '../client';
   import { 
     BioprocessBatchSchema, 
     BioprocessRowSchema 
   } from '@/lib/validation/bioprocess.schema';
   import { z } from 'zod';
   
   const BioprocessListSchema = z.array(BioprocessRowSchema);
   
   export const bioprocessAPI = {
     // Get all batches
     list: (params?: { page?: number; pageSize?: number; status?: string }) =>
       apiClient.get('/bioprocess/batches', {
         params,
         schema: BioprocessListSchema,
       }),
   
     // Get single batch
     get: (id: string) =>
       apiClient.get(`/bioprocess/batches/${id}`, {
         schema: BioprocessBatchSchema,
       }),
   
     // Create new batch
     create: (data: Omit<z.infer<typeof BioprocessBatchSchema>, 'id' | 'createdAt' | 'updatedAt'>) =>
       apiClient.post('/bioprocess/batches', data, {
         schema: BioprocessBatchSchema,
       }),
   
     // Update batch
     update: (id: string, data: Partial<z.infer<typeof BioprocessBatchSchema>>) =>
       apiClient.patch(`/bioprocess/batches/${id}`, data, {
         schema: BioprocessBatchSchema,
       }),
   
     // Delete batch
     delete: (id: string) =>
       apiClient.delete(`/bioprocess/batches/${id}`),
   };
   ```

5. **Export API Interface**
   ```typescript
   // src/lib/api/index.ts
   export { apiClient } from './client';
   export { bioprocessAPI } from './endpoints/bioprocess';
   export * from './errors';
   export * from './types';
   ```

## 4. State Management Implementation

### Goal
Implement TanStack Query for server state and Zustand for client UI state.

### Implementation Steps

1. **Install Dependencies**
   ```bash
   npm install @tanstack/react-query zustand
   npm install -D @tanstack/react-query-devtools
   ```

2. **Setup Query Client**
   ```bash
   touch src/lib/query/client.tsx
   touch src/lib/query/index.ts
   ```
   
   ```typescript
   // src/lib/query/client.tsx
   'use client';
   
   import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
   import { ReactQueryDevtools } from '@tanstack/react-query-devtools';
   import { useState } from 'react';
   
   function makeQueryClient() {
     return new QueryClient({
       defaultOptions: {
         queries: {
           // Stale time: 5 minutes
           staleTime: 5 * 60 * 1000,
           // Cache time: 10 minutes
           gcTime: 10 * 60 * 1000,
           // Retry failed requests 3 times
           retry: 3,
           // Retry delay
           retryDelay: (attemptIndex) => Math.min(1000 * 2 ** attemptIndex, 30000),
           // Refetch on window focus
           refetchOnWindowFocus: false,
         },
         mutations: {
           // Retry failed mutations once
           retry: 1,
         },
       },
     });
   }
   
   let browserQueryClient: QueryClient | undefined = undefined;
   
   function getQueryClient() {
     if (typeof window === 'undefined') {
       // Server: always make a new query client
       return makeQueryClient();
     } else {
       // Browser: make a new query client if we don't already have one
       if (!browserQueryClient) browserQueryClient = makeQueryClient();
       return browserQueryClient;
     }
   }
   
   export function QueryProvider({ children }: { children: React.ReactNode }) {
     // NOTE: useState is used here to ensure we don't re-create the client on every render
     const [queryClient] = useState(() => getQueryClient());
   
     return (
       <QueryClientProvider client={queryClient}>
         {children}
         {process.env.NODE_ENV === 'development' && (
           <ReactQueryDevtools initialIsOpen={false} />
         )}
       </QueryClientProvider>
     );
   }
   ```

3. **Update Root Layout**
   ```typescript
   // src/app/layout.tsx
   import { QueryProvider } from '@/lib/query/client';
   
   export default function RootLayout({
     children,
   }: {
     children: React.ReactNode;
   }) {
     return (
       <html lang="en" suppressHydrationWarning>
         <body>
           <ThemeProvider>
             <QueryProvider>
               {children}
             </QueryProvider>
           </ThemeProvider>
         </body>
       </html>
     );
   }
   ```

4. **Create Query Hooks**
   ```bash
   mkdir -p src/lib/query/queries
   touch src/lib/query/queries/use-bioprocess-data.ts
   ```
   
   ```typescript
   // src/lib/query/queries/use-bioprocess-data.ts
   import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
   import { bioprocessAPI } from '@/lib/api';
   import type { BioprocessBatch, BioprocessRow } from '@/lib/validation/bioprocess.schema';
   
   // Query keys factory
   export const bioprocessKeys = {
     all: ['bioprocess'] as const,
     lists: () => [...bioprocessKeys.all, 'list'] as const,
     list: (filters?: Record<string, unknown>) => 
       [...bioprocessKeys.lists(), filters] as const,
     details: () => [...bioprocessKeys.all, 'detail'] as const,
     detail: (id: string) => [...bioprocessKeys.details(), id] as const,
   };
   
   // Fetch all bioprocess batches
   export function useBioprocessList(params?: { 
     page?: number; 
     pageSize?: number; 
     status?: string 
   }) {
     return useQuery({
       queryKey: bioprocessKeys.list(params),
       queryFn: () => bioprocessAPI.list(params),
       // Keep data fresh for 1 minute
       staleTime: 60 * 1000,
     });
   }
   
   // Fetch single batch
   export function useBioprocessBatch(id: string) {
     return useQuery({
       queryKey: bioprocessKeys.detail(id),
       queryFn: () => bioprocessAPI.get(id),
       enabled: !!id,
     });
   }
   
   // Create new batch
   export function useCreateBioprocess() {
     const queryClient = useQueryClient();
   
     return useMutation({
       mutationFn: (data: Parameters<typeof bioprocessAPI.create>[0]) => 
         bioprocessAPI.create(data),
       onSuccess: () => {
         // Invalidate all lists
         queryClient.invalidateQueries({ 
           queryKey: bioprocessKeys.lists() 
         });
       },
     });
   }
   
   // Update batch
   export function useUpdateBioprocess() {
     const queryClient = useQueryClient();
   
     return useMutation({
       mutationFn: ({ 
         id, 
         data 
       }: { 
         id: string; 
         data: Parameters<typeof bioprocessAPI.update>[1] 
       }) => bioprocessAPI.update(id, data),
       onSuccess: (_, variables) => {
         // Invalidate specific batch
         queryClient.invalidateQueries({ 
           queryKey: bioprocessKeys.detail(variables.id) 
         });
         // Invalidate all lists
         queryClient.invalidateQueries({ 
           queryKey: bioprocessKeys.lists() 
         });
       },
     });
   }
   ```

5. **Create Zustand Stores**
   ```bash
   mkdir -p src/stores
   touch src/stores/ui.store.ts
   touch src/stores/dashboard.store.ts
   ```
   
   ```typescript
   // src/stores/ui.store.ts
   import { create } from 'zustand';
   import { persist } from 'zustand/middleware';
   
   interface UIStore {
     // Sidebar state
     sidebarOpen: boolean;
     sidebarCollapsed: boolean;
     toggleSidebar: () => void;
     setSidebarCollapsed: (collapsed: boolean) => void;
   
     // Modal states
     searchModalOpen: boolean;
     settingsModalOpen: boolean;
     helpModalOpen: boolean;
     setSearchModalOpen: (open: boolean) => void;
     setSettingsModalOpen: (open: boolean) => void;
     setHelpModalOpen: (open: boolean) => void;
   
     // Theme (if not using next-themes)
     theme: 'light' | 'dark' | 'system';
     setTheme: (theme: 'light' | 'dark' | 'system') => void;
   }
   
   export const useUIStore = create<UIStore>()(
     persist(
       (set) => ({
         // Sidebar
         sidebarOpen: true,
         sidebarCollapsed: false,
         toggleSidebar: () => set((state) => ({ 
           sidebarOpen: !state.sidebarOpen 
         })),
         setSidebarCollapsed: (collapsed) => set({ 
           sidebarCollapsed: collapsed 
         }),
   
         // Modals
         searchModalOpen: false,
         settingsModalOpen: false,
         helpModalOpen: false,
         setSearchModalOpen: (open) => set({ searchModalOpen: open }),
         setSettingsModalOpen: (open) => set({ settingsModalOpen: open }),
         setHelpModalOpen: (open) => set({ helpModalOpen: open }),
   
         // Theme
         theme: 'system',
         setTheme: (theme) => set({ theme }),
       }),
       {
         name: 'ui-store',
         partialize: (state) => ({
           sidebarCollapsed: state.sidebarCollapsed,
           theme: state.theme,
         }),
       }
     )
   );
   ```
   
   ```typescript
   // src/stores/dashboard.store.ts
   import { create } from 'zustand';
   import { persist } from 'zustand/middleware';
   
   interface TimeRange {
     start: Date;
     end: Date;
   }
   
   interface DashboardStore {
     // Batch selection
     selectedBatchIds: string[];
     comparisonMode: boolean;
     toggleBatchSelection: (batchId: string) => void;
     clearBatchSelection: () => void;
     setComparisonMode: (enabled: boolean) => void;
   
     // Time range
     timeRange: TimeRange;
     setTimeRange: (range: TimeRange) => void;
     
     // View preferences
     chartType: 'line' | 'scatter' | 'bar';
     gridView: 'compact' | 'detailed';
     setChartType: (type: 'line' | 'scatter' | 'bar') => void;
     setGridView: (view: 'compact' | 'detailed') => void;
     
     // Filters
     statusFilter: 'all' | 'active' | 'complete' | 'failed';
     phaseFilter: string[];
     setStatusFilter: (status: 'all' | 'active' | 'complete' | 'failed') => void;
     setPhaseFilter: (phases: string[]) => void;
   }
   
   export const useDashboardStore = create<DashboardStore>()(
     persist(
       (set) => ({
         // Batch selection
         selectedBatchIds: [],
         comparisonMode: false,
         toggleBatchSelection: (batchId) =>
           set((state) => ({
             selectedBatchIds: state.selectedBatchIds.includes(batchId)
               ? state.selectedBatchIds.filter(id => id !== batchId)
               : [...state.selectedBatchIds, batchId],
           })),
         clearBatchSelection: () => set({ selectedBatchIds: [] }),
         setComparisonMode: (enabled) => set({ comparisonMode: enabled }),
   
         // Time range (default: last 7 days)
         timeRange: {
           start: new Date(Date.now() - 7 * 24 * 60 * 60 * 1000),
           end: new Date(),
         },
         setTimeRange: (range) => set({ timeRange: range }),
   
         // View preferences
         chartType: 'line',
         gridView: 'compact',
         setChartType: (type) => set({ chartType: type }),
         setGridView: (view) => set({ gridView: view }),
   
         // Filters
         statusFilter: 'all',
         phaseFilter: [],
         setStatusFilter: (status) => set({ statusFilter: status }),
         setPhaseFilter: (phases) => set({ phaseFilter: phases }),
       }),
       {
         name: 'dashboard-store',
         partialize: (state) => ({
           timeRange: state.timeRange,
           chartType: state.chartType,
           gridView: state.gridView,
           comparisonMode: state.comparisonMode,
         }),
       }
     )
   );
   ```

6. **Update Components to Use State Management**
   ```typescript
   // src/features/analytics/components/bioprocess-grid.tsx
   'use client';
   
   import { useBioprocessList } from '@/lib/query/queries/use-bioprocess-data';
   import { useDashboardStore } from '@/stores/dashboard.store';
   import { Skeleton } from '@/components/ui/skeleton';
   
   export function BioprocessGrid() {
     const { statusFilter, phaseFilter } = useDashboardStore();
     
     const { data, isLoading, error } = useBioprocessList({
       status: statusFilter === 'all' ? undefined : statusFilter,
     });
     
     if (isLoading) {
       return <Skeleton className="h-[400px]" />;
     }
     
     if (error) {
       return (
         <div className="text-center py-8 text-destructive">
           Failed to load bioprocess data
         </div>
       );
     }
     
     // Filter data based on phase filter
     const filteredData = phaseFilter.length > 0
       ? data?.filter(item => phaseFilter.includes(item.phase))
       : data;
     
     // Rest of the component...
   }
   ```

## 5. Testing Framework Setup

### Goal
Set up Vitest with Testing Library for comprehensive testing.

### Implementation Steps

1. **Install Testing Dependencies**
   ```bash
   npm install -D vitest @testing-library/react @testing-library/jest-dom @testing-library/user-event @vitejs/plugin-react jsdom
   npm install -D @testing-library/react-hooks @types/node
   ```

2. **Configure Vitest**
   ```bash
   touch vitest.config.ts
   ```
   
   ```typescript
   // vitest.config.ts
   import { defineConfig } from 'vitest/config';
   import react from '@vitejs/plugin-react';
   import path from 'path';
   
   export default defineConfig({
     plugins: [react()],
     test: {
       environment: 'jsdom',
       setupFiles: ['./src/tests/setup.ts'],
       globals: true,
       coverage: {
         reporter: ['text', 'json', 'html'],
         exclude: [
           'node_modules/',
           'src/tests/',
           '**/*.d.ts',
           '**/*.config.*',
           '**/*.types.ts',
           '**/index.ts',
         ],
         thresholds: {
           branches: 80,
           functions: 80,
           lines: 80,
           statements: 80,
         },
       },
     },
     resolve: {
       alias: {
         '@': path.resolve(__dirname, './src'),
       },
     },
   });
   ```

3. **Create Test Setup**
   ```bash
   mkdir -p src/tests
   touch src/tests/setup.ts
   touch src/tests/test-utils.tsx
   ```
   
   ```typescript
   // src/tests/setup.ts
   import '@testing-library/jest-dom';
   import { cleanup } from '@testing-library/react';
   import { afterEach } from 'vitest';
   
   // Cleanup after each test
   afterEach(() => {
     cleanup();
   });
   
   // Mock Next.js router
   vi.mock('next/navigation', () => ({
     useRouter: () => ({
       push: vi.fn(),
       replace: vi.fn(),
       prefetch: vi.fn(),
       back: vi.fn(),
     }),
     useSearchParams: () => ({
       get: vi.fn(),
     }),
     usePathname: () => '/',
   }));
   
   // Mock window.matchMedia
   Object.defineProperty(window, 'matchMedia', {
     writable: true,
     value: vi.fn().mockImplementation(query => ({
       matches: false,
       media: query,
       onchange: null,
       addListener: vi.fn(),
       removeListener: vi.fn(),
       addEventListener: vi.fn(),
       removeEventListener: vi.fn(),
       dispatchEvent: vi.fn(),
     })),
   });
   ```
   
   ```typescript
   // src/tests/test-utils.tsx
   import { ReactElement } from 'react';
   import { render, RenderOptions } from '@testing-library/react';
   import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
   import { ThemeProvider } from '@/components/theme-provider';
   
   // Create a custom render function that includes providers
   function createTestQueryClient() {
     return new QueryClient({
       defaultOptions: {
         queries: {
           retry: false,
           gcTime: 0,
         },
         mutations: {
           retry: false,
         },
       },
     });
   }
   
   interface CustomRenderOptions extends Omit<RenderOptions, 'wrapper'> {
     queryClient?: QueryClient;
   }
   
   function customRender(
     ui: ReactElement,
     options?: CustomRenderOptions
   ) {
     const { queryClient = createTestQueryClient(), ...renderOptions } = options || {};
   
     function Wrapper({ children }: { children: React.ReactNode }) {
       return (
         <QueryClientProvider client={queryClient}>
           <ThemeProvider>
             {children}
           </ThemeProvider>
         </QueryClientProvider>
       );
     }
   
     return render(ui, { wrapper: Wrapper, ...renderOptions });
   }
   
   // Re-export everything
   export * from '@testing-library/react';
   export { customRender as render, createTestQueryClient };
   ```

4. **Create Example Tests**
   ```bash
   mkdir -p src/features/analytics/components/__tests__
   touch src/features/analytics/components/__tests__/summary-metrics.test.tsx
   ```
   
   ```typescript
   // src/features/analytics/components/__tests__/summary-metrics.test.tsx
   import { render, screen } from '@/tests/test-utils';
   import { SummaryMetrics } from '../summary-metrics';
   
   describe('SummaryMetrics', () => {
     const mockData = {
       totalBatches: 24,
       activeBatches: 8,
       averageYield: 87.5,
       successRate: 92.3,
     };
   
     it('renders all metric cards', () => {
       render(<SummaryMetrics data={mockData} />);
       
       expect(screen.getByText('Total Batches')).toBeInTheDocument();
       expect(screen.getByText('24')).toBeInTheDocument();
       
       expect(screen.getByText('Active Batches')).toBeInTheDocument();
       expect(screen.getByText('8')).toBeInTheDocument();
       
       expect(screen.getByText('Average Yield')).toBeInTheDocument();
       expect(screen.getByText('87.5%')).toBeInTheDocument();
       
       expect(screen.getByText('Success Rate')).toBeInTheDocument();
       expect(screen.getByText('92.3%')).toBeInTheDocument();
     });
   
     it('handles zero values correctly', () => {
       const zeroData = {
         totalBatches: 0,
         activeBatches: 0,
         averageYield: 0,
         successRate: 0,
       };
       
       render(<SummaryMetrics data={zeroData} />);
       
       expect(screen.getAllByText('0')).toHaveLength(2);
       expect(screen.getAllByText('0%')).toHaveLength(2);
     });
   });
   ```

5. **Add Test Scripts**
   ```json
   // package.json
   {
     "scripts": {
       "test": "vitest",
       "test:ui": "vitest --ui",
       "test:coverage": "vitest run --coverage",
       "test:watch": "vitest watch"
     }
   }
   ```

## 6. Feature Module Restructuring

### Goal
Restructure features to follow the complete module pattern with types, hooks, and proper exports.

### Implementation Steps

1. **Create Complete Feature Structure**
   ```bash
   # For analytics feature
   mkdir -p src/features/analytics/types
   mkdir -p src/features/analytics/hooks
   touch src/features/analytics/types/index.ts
   touch src/features/analytics/hooks/index.ts
   touch src/features/analytics/index.ts
   ```

2. **Move Types to Dedicated Files**
   ```typescript
   // src/features/analytics/types/analytics.types.ts
   export interface SummaryMetricsData {
     totalBatches: number;
     activeBatches: number;
     averageYield: number;
     successRate: number;
   }
   
   export interface RecentActivityItem {
     id: string;
     timestamp: string;
     action: string;
     user: string;
     details: string;
   }
   
   export interface ChartDataPoint {
     timestamp: string;
     value: number;
     label: string;
   }
   
   export interface AnalyticsFilters {
     dateRange: {
       start: Date;
       end: Date;
     };
     batchIds?: string[];
     measurementTypes?: string[];
   }
   ```

3. **Create Feature-Specific Hooks**
   ```typescript
   // src/features/analytics/hooks/use-analytics-filters.ts
   import { useState, useMemo } from 'react';
   import { AnalyticsFilters } from '../types';
   
   export function useAnalyticsFilters(initialFilters?: Partial<AnalyticsFilters>) {
     const [filters, setFilters] = useState<AnalyticsFilters>({
       dateRange: {
         start: new Date(Date.now() - 7 * 24 * 60 * 60 * 1000),
         end: new Date(),
       },
       ...initialFilters,
     });
   
     const updateDateRange = (start: Date, end: Date) => {
       setFilters(prev => ({
         ...prev,
         dateRange: { start, end },
       }));
     };
   
     const updateBatchIds = (batchIds: string[]) => {
       setFilters(prev => ({
         ...prev,
         batchIds,
       }));
     };
   
     const clearFilters = () => {
       setFilters({
         dateRange: {
           start: new Date(Date.now() - 7 * 24 * 60 * 60 * 1000),
           end: new Date(),
         },
       });
     };
   
     return {
       filters,
       updateDateRange,
       updateBatchIds,
       clearFilters,
     };
   }
   ```

4. **Create Public API Exports**
   ```typescript
   // src/features/analytics/index.ts
   // Components
   export { AnalyticsView } from './analytics-view';
   export { BioprocessChart } from './components/bioprocess-chart-echarts';
   export { BioprocessGrid } from './components/bioprocess-grid';
   export { SummaryMetrics } from './components/summary-metrics';
   export { RecentActivity } from './components/recent-activity';
   
   // Types
   export type {
     SummaryMetricsData,
     RecentActivityItem,
     ChartDataPoint,
     AnalyticsFilters,
   } from './types';
   
   // Hooks
   export { useAnalyticsFilters } from './hooks/use-analytics-filters';
   ```

5. **Apply Pattern to All Features**
   ```bash
   # Repeat for each feature
   for feature in data-library equipment projects reports team upload; do
     mkdir -p src/features/$feature/types
     mkdir -p src/features/$feature/hooks
     mkdir -p src/features/$feature/lib
     touch src/features/$feature/types/index.ts
     touch src/features/$feature/hooks/index.ts
     touch src/features/$feature/index.ts
   done
   ```

## 7. Performance Monitoring Implementation

### Goal
Implement comprehensive performance monitoring for development and production.

### Implementation Steps

1. **Enhance Performance Monitor Component**
   ```typescript
   // src/components/performance-monitor.tsx
   'use client';
   
   import { useEffect, useState } from 'react';
   import { Card } from '@/components/ui/card';
   
   interface PerformanceMetrics {
     fps: number;
     memory: {
       used: number;
       limit: number;
     };
     renderTime: number;
   }
   
   export function PerformanceMonitor() {
     const [metrics, setMetrics] = useState<PerformanceMetrics>({
       fps: 0,
       memory: { used: 0, limit: 0 },
       renderTime: 0,
     });
     const [isVisible, setIsVisible] = useState(false);
   
     useEffect(() => {
       if (process.env.NODE_ENV !== 'development') return;
   
       let frameCount = 0;
       let lastTime = performance.now();
       let rafId: number;
   
       const measureFPS = () => {
         const currentTime = performance.now();
         frameCount++;
   
         if (currentTime >= lastTime + 1000) {
           const fps = Math.round((frameCount * 1000) / (currentTime - lastTime));
           
           const memory = (performance as any).memory;
           
           setMetrics({
             fps,
             memory: memory ? {
               used: Math.round(memory.usedJSHeapSize / 1048576),
               limit: Math.round(memory.jsHeapSizeLimit / 1048576),
             } : { used: 0, limit: 0 },
             renderTime: Math.round(currentTime - lastTime),
           });
   
           frameCount = 0;
           lastTime = currentTime;
         }
   
         rafId = requestAnimationFrame(measureFPS);
       };
   
       measureFPS();
   
       // Keyboard shortcut to toggle visibility
       const handleKeyPress = (e: KeyboardEvent) => {
         if (e.ctrlKey && e.shiftKey && e.key === 'P') {
           setIsVisible(prev => !prev);
         }
       };
   
       window.addEventListener('keydown', handleKeyPress);
   
       return () => {
         cancelAnimationFrame(rafId);
         window.removeEventListener('keydown', handleKeyPress);
       };
     }, []);
   
     if (process.env.NODE_ENV !== 'development' || !isVisible) {
       return null;
     }
   
     return (
       <Card className="fixed bottom-4 right-4 p-4 z-50 bg-background/95 backdrop-blur">
         <div className="space-y-2 text-sm font-mono">
           <div>FPS: {metrics.fps}</div>
           <div>
             Memory: {metrics.memory.used}MB / {metrics.memory.limit}MB
           </div>
           <div>Render: {metrics.renderTime}ms</div>
         </div>
       </Card>
     );
   }
   ```

2. **Add React Profiler Wrapper**
   ```typescript
   // src/components/profiler-wrapper.tsx
   import { Profiler, ProfilerOnRenderCallback } from 'react';
   
   const onRender: ProfilerOnRenderCallback = (
     id,
     phase,
     actualDuration,
     baseDuration,
     startTime,
     commitTime
   ) => {
     if (process.env.NODE_ENV === 'development') {
       console.log(`Profiler [${id}]:`, {
         phase,
         actualDuration,
         baseDuration,
         startTime,
         commitTime,
       });
   
       // Send to analytics in production
       if (actualDuration > 16) {
         console.warn(`Slow render in ${id}: ${actualDuration}ms`);
       }
     }
   };
   
   export function ProfilerWrapper({
     id,
     children,
   }: {
     id: string;
     children: React.ReactNode;
   }) {
     if (process.env.NODE_ENV === 'production') {
       return <>{children}</>;
     }
   
     return (
       <Profiler id={id} onRender={onRender}>
         {children}
       </Profiler>
     );
   }
   ```

3. **Wrap Heavy Components**
   ```typescript
   // src/features/analytics/components/bioprocess-chart-echarts.tsx
   import { ProfilerWrapper } from '@/components/profiler-wrapper';
   
   export function BioprocessChart() {
     return (
       <ProfilerWrapper id="bioprocess-chart">
         {/* Existing chart implementation */}
       </ProfilerWrapper>
     );
   }
   ```

## 8. Real-time Updates Implementation

### Goal
Implement Server-Sent Events for real-time data updates.

### Implementation Steps

1. **Create SSE Hook**
   ```typescript
   // src/hooks/use-sse.ts
   import { useEffect, useRef, useState } from 'react';
   
   interface UseSSEOptions {
     onMessage?: (data: any) => void;
     onError?: (error: Event) => void;
     onOpen?: () => void;
     reconnectInterval?: number;
     reconnectAttempts?: number;
   }
   
   export function useSSE(url: string, options: UseSSEOptions = {}) {
     const {
       onMessage,
       onError,
       onOpen,
       reconnectInterval = 5000,
       reconnectAttempts = 5,
     } = options;
   
     const [status, setStatus] = useState<'connecting' | 'open' | 'closed' | 'error'>('connecting');
     const [lastEventId, setLastEventId] = useState<string | null>(null);
     const eventSourceRef = useRef<EventSource | null>(null);
     const reconnectCountRef = useRef(0);
     const reconnectTimeoutRef = useRef<NodeJS.Timeout>();
   
     useEffect(() => {
       let isMounted = true;
   
       const connect = () => {
         if (!isMounted) return;
   
         const eventSource = new EventSource(url);
         eventSourceRef.current = eventSource;
   
         eventSource.onopen = () => {
           if (!isMounted) return;
           setStatus('open');
           reconnectCountRef.current = 0;
           onOpen?.();
         };
   
         eventSource.onmessage = (event) => {
           if (!isMounted) return;
           setLastEventId(event.lastEventId);
           
           try {
             const data = JSON.parse(event.data);
             onMessage?.(data);
           } catch (error) {
             console.error('Failed to parse SSE data:', error);
           }
         };
   
         eventSource.onerror = (error) => {
           if (!isMounted) return;
           setStatus('error');
           onError?.(error);
           
           eventSource.close();
           
           if (reconnectCountRef.current < reconnectAttempts) {
             reconnectCountRef.current++;
             const delay = reconnectInterval * Math.pow(2, reconnectCountRef.current - 1);
             
             reconnectTimeoutRef.current = setTimeout(() => {
               if (isMounted) {
                 setStatus('connecting');
                 connect();
               }
             }, delay);
           } else {
             setStatus('closed');
           }
         };
       };
   
       connect();
   
       return () => {
         isMounted = false;
         eventSourceRef.current?.close();
         if (reconnectTimeoutRef.current) {
           clearTimeout(reconnectTimeoutRef.current);
         }
       };
     }, [url, onMessage, onError, onOpen, reconnectInterval, reconnectAttempts]);
   
     const close = () => {
       eventSourceRef.current?.close();
       setStatus('closed');
     };
   
     return { status, lastEventId, close };
   }
   ```

2. **Create Real-time Updates Hook**
   ```typescript
   // src/features/analytics/hooks/use-real-time-updates.ts
   import { useQueryClient } from '@tanstack/react-query';
   import { useSSE } from '@/hooks/use-sse';
   import { bioprocessKeys } from '@/lib/query/queries/use-bioprocess-data';
   import { MeasurementSchema } from '@/lib/validation/measurement.schema';
   
   export function useRealTimeUpdates(batchId: string) {
     const queryClient = useQueryClient();
   
     const { status } = useSSE(`/api/batches/${batchId}/stream`, {
       onMessage: (data) => {
         // Validate incoming data
         const result = MeasurementSchema.safeParse(data);
         if (!result.success) {
           console.error('Invalid measurement data:', result.error);
           return;
         }
   
         // Update query cache
         queryClient.setQueryData(
           bioprocessKeys.detail(batchId),
           (oldData: any) => {
             if (!oldData) return oldData;
             
             return {
               ...oldData,
               measurements: [...oldData.measurements, result.data],
             };
           }
         );
   
         // Invalidate list queries to update aggregates
         queryClient.invalidateQueries({
           queryKey: bioprocessKeys.lists(),
           refetchType: 'none', // Don't refetch, just mark as stale
         });
       },
       onError: (error) => {
         console.error('SSE connection error:', error);
       },
     });
   
     return { connectionStatus: status };
   }
   ```

3. **Integrate with Components**
   ```typescript
   // src/features/analytics/components/bioprocess-chart-live.tsx
   'use client';
   
   import { useRealTimeUpdates } from '../hooks/use-real-time-updates';
   import { Badge } from '@/components/ui/badge';
   
   export function BioprocessChartLive({ batchId }: { batchId: string }) {
     const { connectionStatus } = useRealTimeUpdates(batchId);
   
     return (
       <div className="relative">
         {connectionStatus === 'open' && (
           <Badge variant="default" className="absolute top-2 right-2">
             <span className="w-2 h-2 bg-green-500 rounded-full animate-pulse mr-2" />
             Live
           </Badge>
         )}
         
         {/* Rest of chart implementation */}
       </div>
     );
   }
   ```

## Next Steps

This implementation plan provides concrete, actionable steps for each best practice. Follow the order based on priority and dependencies between features.