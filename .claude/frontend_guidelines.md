# FermPlot Frontend Development Guidelines

## Core Best Practices (Non-negotiable)

### 1. Server-First Architecture
**Always default to Server Components unless client interactivity is required.**

```typescript
// ✅ GOOD - Server Component by default
export default async function DataView() {
  const data = await fetchData();
  return <DataTable data={data} />;
}

// ❌ BAD - Unnecessary client component
'use client'
export default function DataView() {
  const [data, setData] = useState([]);
  useEffect(() => { fetchData().then(setData) }, []);
  return <DataTable data={data} />;
}
```

### 2. Type Safety First
**All data structures must have explicit TypeScript types. No `any` types in production code.**

```typescript
// ✅ GOOD - Explicit types
interface BioprocessMeasurement {
  id: string;
  timestamp: Date;
  value: number;
  unit: 'g/L' | 'OD600' | 'pH';
  quality: 'good' | 'suspect' | 'bad';
}

// ❌ BAD - Loose typing
const processMeasurement = (data: any) => { /* ... */ }
```

### 3. Feature Module Pattern
**Each feature must be self-contained with its own components, hooks, and utilities.**

```
src/features/
├── analytics/
│   ├── components/
│   ├── hooks/
│   ├── lib/
│   ├── types/
│   └── index.ts
```

### 4. Suspense Boundaries for Data Fetching
**All async data fetching must be wrapped in Suspense with appropriate loading states.**

```typescript
// ✅ GOOD
<Suspense fallback={<ChartSkeleton />}>
  <AsyncChart />
</Suspense>

// ❌ BAD - No loading state
<AsyncChart />
```

### 5. File Naming Conventions
- **Component files**: `component-name.tsx` (kebab-case)
- **Hook files**: `use-hook-name.ts` (kebab-case)
- **Type files**: `[domain].types.ts` (kebab-case)
- **Utility files**: `[domain].utils.ts` (kebab-case)
- **Component exports**: Use PascalCase for the actual component

```typescript
// File: components/bioprocess-chart.tsx
export function BioprocessChart() { /* ... */ }

// File: hooks/use-bioprocess-data.ts
export function useBioprocessData() { /* ... */ }
```

### 6. Error Boundaries at Feature Level
**Each feature must have error boundaries to prevent cascade failures.**

```typescript
export default function FeaturePage() {
  return (
    <ErrorBoundary fallback={<ErrorFallback />}>
      <FeatureContent />
    </ErrorBoundary>
  );
}
```

### 7. Data Validation at Boundaries
**All external data must be validated using Zod before use.**

```typescript
// lib/validation/bioprocess.schema.ts
import { z } from 'zod';

export const BioprocessDataSchema = z.object({
  batchId: z.string().regex(/^BATCH-\d{4}-\d{3}$/),
  measurements: z.array(MeasurementSchema),
});

export type BioprocessData = z.infer<typeof BioprocessDataSchema>;

// In your data fetching
export async function fetchBioprocessData(): Promise<BioprocessData> {
  const response = await fetch('/api/bioprocess');
  const data = await response.json();
  return BioprocessDataSchema.parse(data);
}
```

### 8. Performance Monitoring
**All data-heavy components must track rendering performance in development.**

```typescript
// components/performance-wrapper.tsx
import { Profiler } from 'react';

export function PerformanceWrapper({ 
  id, 
  children 
}: { 
  id: string; 
  children: React.ReactNode 
}) {
  if (process.env.NODE_ENV === 'development') {
    return (
      <Profiler id={id} onRender={logPerformance}>
        {children}
      </Profiler>
    );
  }
  return <>{children}</>;
}
```

### 9. Accessibility Standards
**All interactive elements must be keyboard accessible and screen reader friendly.**

```typescript
// ✅ GOOD
<Button
  aria-label="Export bioprocess data"
  onClick={handleExport}
>
  <IconDownload aria-hidden="true" />
  Export
</Button>

// ❌ BAD
<div onClick={handleExport}>Export</div>
```

### 10. CSS Architecture
**Use Tailwind utility classes with CSS custom properties for theming.**

```tsx
// ✅ GOOD - Theme-aware styling
className="bg-background text-foreground border-border"

// ❌ BAD - Hardcoded colors
className="bg-white text-gray-900 border-gray-200"
```

## Chosen Architecture Patterns

### State Management: TanStack Query + Zustand Hybrid

**Architectural Decision**: Use TanStack Query for all server state and Zustand for complex client UI state only.

```typescript
// Directory structure
src/
├── lib/
│   ├── api/
│   │   ├── client.ts           // API client setup
│   │   └── endpoints/          // API endpoint functions
│   └── query/
│       ├── queries/            // Query hooks
│       └── mutations/          // Mutation hooks
└── stores/
    ├── ui.store.ts            // UI state (sidebar, modals)
    └── dashboard.store.ts     // Dashboard-specific state
```

**Integration Pattern**:
```typescript
// lib/query/queries/use-bioprocess-data.ts
import { useQuery } from '@tanstack/react-query';
import { api } from '@/lib/api/client';

export function useBioprocessData(batchId: string) {
  return useQuery({
    queryKey: ['bioprocess', batchId],
    queryFn: () => api.bioprocess.getBatch(batchId),
    staleTime: 5 * 60 * 1000,
    gcTime: 10 * 60 * 1000,
  });
}

// stores/dashboard.store.ts
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

interface DashboardStore {
  selectedBatchIds: string[];
  comparisonMode: boolean;
  timeRange: { start: Date; end: Date };
  toggleBatchSelection: (batchId: string) => void;
  setComparisonMode: (enabled: boolean) => void;
}

export const useDashboardStore = create<DashboardStore>()(
  persist(
    (set) => ({
      selectedBatchIds: [],
      comparisonMode: false,
      timeRange: { 
        start: new Date(Date.now() - 7 * 24 * 60 * 60 * 1000),
        end: new Date() 
      },
      toggleBatchSelection: (batchId) =>
        set((state) => ({
          selectedBatchIds: state.selectedBatchIds.includes(batchId)
            ? state.selectedBatchIds.filter(id => id !== batchId)
            : [...state.selectedBatchIds, batchId]
        })),
      setComparisonMode: (enabled) => set({ comparisonMode: enabled }),
    }),
    {
      name: 'dashboard-settings',
      partialize: (state) => ({ 
        timeRange: state.timeRange,
        comparisonMode: state.comparisonMode 
      }),
    }
  )
);
```

### Data Fetching: Parallel Fetching with Streaming

**Architectural Decision**: Use parallel fetching for independent data and streaming for progressive loading.

```typescript
// app/(dashboard)/analytics/page.tsx
export default async function AnalyticsPage() {
  // Parallel fetch for independent data
  const [summaryMetrics, recentActivity] = await Promise.all([
    fetchSummaryMetrics(),
    fetchRecentActivity(),
  ]);

  return (
    <div className="space-y-8">
      <SummaryMetrics data={summaryMetrics} />
      
      {/* Stream heavy data */}
      <Suspense fallback={<ChartSkeleton />}>
        <BioprocessChart />
      </Suspense>
      
      <Suspense fallback={<GridSkeleton />}>
        <BioprocessGrid />
      </Suspense>
      
      <RecentActivity data={recentActivity} />
    </div>
  );
}
```

### Component Organization: Feature-First with Shared UI

**Architectural Decision**: Keep feature-first organization with a shared UI component library.

```
src/
├── components/
│   └── ui/                    // Shared, reusable UI components
│       ├── button.tsx
│       ├── card.tsx
│       └── data-table/        // Complex shared components
│           ├── data-table.tsx
│           ├── data-table-toolbar.tsx
│           └── index.ts
├── features/
│   ├── analytics/
│   │   ├── components/        // Feature-specific components
│   │   │   ├── bioprocess-chart.tsx
│   │   │   └── bioprocess-grid.tsx
│   │   ├── hooks/
│   │   │   └── use-bioprocess-filters.ts
│   │   ├── lib/
│   │   │   └── data-transformers.ts
│   │   ├── types/
│   │   │   └── analytics.types.ts
│   │   └── index.ts          // Public API exports
│   └── shared/               // Cross-feature shared logic
│       ├── hooks/
│       │   └── use-batch-selection.ts
│       └── utils/
│           └── date-formatters.ts
```

### Testing Strategy: Testing Trophy with Component Focus

**Architectural Decision**: Follow the testing trophy with emphasis on integration tests.

```
tests/
├── unit/                      // 40% - Business logic, utilities
├── integration/               // 50% - Component + API integration
└── e2e/                      // 10% - Critical user journeys
```

**Testing Setup**:
```typescript
// vitest.config.ts
export default defineConfig({
  test: {
    environment: 'jsdom',
    setupFiles: ['./tests/setup.ts'],
    coverage: {
      exclude: ['**/*.types.ts', '**/*.stories.tsx'],
      thresholds: {
        branches: 80,
        functions: 80,
        lines: 80,
        statements: 80,
      },
    },
  },
});

// tests/integration/bioprocess-grid.test.tsx
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { BioprocessGrid } from '@/features/analytics/components/bioprocess-grid';

const createWrapper = () => {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  
  return ({ children }: { children: React.ReactNode }) => (
    <QueryClientProvider client={queryClient}>
      {children}
    </QueryClientProvider>
  );
};

describe('BioprocessGrid', () => {
  it('displays data with proper filtering', async () => {
    const { rerender } = render(<BioprocessGrid />, {
      wrapper: createWrapper(),
    });
    
    await waitFor(() => {
      expect(screen.getByText('BATCH-2024-001')).toBeInTheDocument();
    });
    
    // Test filtering behavior
    // ...
  });
});
```

### Performance Optimization: Progressive Enhancement

**Architectural Decision**: Start with route-based splitting, add component-level splitting for heavy components.

```typescript
// lib/dynamic-imports.ts
import dynamic from 'next/dynamic';

// Heavy chart component with loading state
export const BioprocessChart = dynamic(
  () => import('@/features/analytics/components/bioprocess-chart').then(mod => mod.BioprocessChart),
  {
    ssr: false,
    loading: () => <ChartSkeleton />,
  }
);

// Data grid with virtual scrolling
export const VirtualizedGrid = dynamic(
  () => import('@/components/ui/virtualized-grid').then(mod => mod.VirtualizedGrid),
  {
    ssr: false,
    loading: () => <GridSkeleton />,
  }
);
```

### API Layer Architecture

**Architectural Decision**: Type-safe API client with automatic error handling and retries.

```typescript
// lib/api/client.ts
import { z } from 'zod';

class APIClient {
  private baseURL: string;
  
  constructor() {
    this.baseURL = process.env.NEXT_PUBLIC_API_URL || '/api';
  }
  
  private async request<T>(
    endpoint: string,
    options: RequestInit & { schema?: z.ZodSchema<T> }
  ): Promise<T> {
    const { schema, ...init } = options;
    
    try {
      const response = await fetch(`${this.baseURL}${endpoint}`, {
        ...init,
        headers: {
          'Content-Type': 'application/json',
          ...init.headers,
        },
      });
      
      if (!response.ok) {
        throw new APIError(response.status, await response.text());
      }
      
      const data = await response.json();
      
      if (schema) {
        return schema.parse(data);
      }
      
      return data;
    } catch (error) {
      if (error instanceof z.ZodError) {
        throw new ValidationError('Invalid API response', error);
      }
      throw error;
    }
  }
  
  // Namespaced API endpoints
  bioprocess = {
    getBatch: (id: string) => 
      this.request(`/bioprocess/batches/${id}`, {
        method: 'GET',
        schema: BioprocessBatchSchema,
      }),
    
    updateMeasurement: (id: string, data: UpdateMeasurementDTO) =>
      this.request(`/bioprocess/measurements/${id}`, {
        method: 'PATCH',
        body: JSON.stringify(data),
        schema: MeasurementSchema,
      }),
  };
}

export const api = new APIClient();
```

### Real-time Updates: Server-Sent Events

**Architectural Decision**: Use SSE for real-time updates with automatic reconnection.

```typescript
// hooks/use-real-time-updates.ts
export function useRealTimeUpdates(batchId: string) {
  const queryClient = useQueryClient();
  
  useEffect(() => {
    const eventSource = new EventSource(`/api/batches/${batchId}/stream`);
    
    eventSource.onmessage = (event) => {
      const update = JSON.parse(event.data);
      
      // Update query cache
      queryClient.setQueryData(
        ['bioprocess', batchId],
        (old: any) => ({
          ...old,
          measurements: [...old.measurements, update],
        })
      );
    };
    
    eventSource.onerror = () => {
      console.error('SSE connection error, reconnecting...');
      eventSource.close();
      // Implement exponential backoff reconnection
    };
    
    return () => eventSource.close();
  }, [batchId, queryClient]);
}
```

## Directory Structure Summary

```
src/
├── app/                      # Next.js app directory
├── components/
│   ├── ui/                  # Shared UI components
│   └── providers/           # App-level providers
├── features/                # Feature modules
│   ├── analytics/
│   ├── equipment/
│   └── shared/             # Cross-feature shared
├── hooks/                   # Global hooks
├── lib/
│   ├── api/                # API client and endpoints
│   ├── query/              # TanStack Query setup
│   ├── validation/         # Zod schemas
│   └── utils/              # Global utilities
├── stores/                 # Zustand stores
└── types/                  # Global TypeScript types
```