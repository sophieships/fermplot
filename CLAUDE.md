# FermPlot - Bioprocess Data Analysis Platform

## Project Overview

FermPlot is a web-based bioprocess data analysis platform designed for bioprocess scientists, biochemical engineers, and researchers in biotechnology and biopharmaceutical development. The platform enables users to upload, visualize, and analyze bioprocess data, facilitating process understanding, optimization, and troubleshooting.

## Tech Stack

- **Framework**: Next.js 15 (App Router) with React 19
- **Language**: TypeScript (strict mode, no `any` types)
- **Styling**: Tailwind CSS 4 with next-themes
- **UI Components**: shadcn/ui (Radix UI primitives)
- **Charts**: ECharts (echarts-for-react)
- **Data Grid**: AG-Grid Community
- **Data Validation**: Zod schemas
- **Testing**: Vitest with happy-dom
- **Linting**: ESLint with Next.js config

## Development Commands

```bash
# Development
npm run dev          # Start development server with Turbopack
npm run build        # Production build
npm run start        # Start production server
npm run lint         # Run ESLint

# Testing
npm run test         # Run Vitest tests
npm run test:ui      # Run tests with UI
npm run test:run     # Run tests once (CI mode)

# Performance Monitoring
npm run perf         # Production performance analysis
npm run perf:dev     # Development performance test
npm run perf:compare # Compare with main branch
npm run perf:verify  # Verify branch state

# Bundle Analysis
npm run build:analyze # Analyze bundle size
```

## Core Architecture Patterns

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

### 3. Data Validation at Boundaries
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

### 4. Feature Module Pattern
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

### 5. Error Boundaries at Feature Level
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

### 6. Suspense Boundaries for Data Fetching
**All async data fetching must be wrapped in Suspense with appropriate loading states.**

```typescript
// ✅ GOOD
<Suspense fallback={<ChartSkeleton />}>
  <AsyncChart />
</Suspense>

// ❌ BAD - No loading state
<AsyncChart />
```

## File Naming Conventions

- **Component files**: `component-name.tsx` (kebab-case)
- **Hook files**: `use-hook-name.ts` (kebab-case)
- **Type files**: `[domain].types.ts` (kebab-case)
- **Utility files**: `[domain].utils.ts` (kebab-case)
- **Schema files**: `[domain].schema.ts` (kebab-case)
- **Component exports**: Use PascalCase for the actual component

```typescript
// File: components/bioprocess-chart.tsx
export function BioprocessChart() { /* ... */ }

// File: hooks/use-bioprocess-data.ts
export function useBioprocessData() { /* ... */ }
```

## Directory Structure

```
src/
├── app/                      # Next.js app directory (routes)
│   ├── (dashboard)/         # Route groups
│   ├── globals.css          # Global styles
│   ├── layout.tsx           # Root layout
│   └── page.tsx             # Home page
├── components/
│   ├── ui/                  # Shared UI components (shadcn/ui)
│   ├── modals/              # Modal components
│   ├── error-boundary.tsx   # Error boundary components
│   └── theme-provider.tsx   # Theme and providers
├── features/                # Feature modules
│   ├── analytics/
│   │   ├── components/      # Feature-specific components
│   │   ├── lib/             # Data fetching and utilities
│   │   └── analytics-view.tsx
│   ├── data-library/
│   ├── equipment/
│   ├── projects/
│   ├── reports/
│   ├── team/
│   └── upload/
├── hooks/                   # Global custom hooks
├── lib/
│   ├── api/                 # API client and endpoints
│   │   ├── client.ts        # Main API client
│   │   ├── endpoints/       # Domain-specific endpoints
│   │   ├── errors.ts        # Error handling
│   │   └── types.ts         # API types
│   ├── validation/          # Zod schemas
│   │   ├── bioprocess.schema.ts
│   │   ├── common.schema.ts
│   │   └── utils.ts
│   └── utils.ts             # Global utilities
└── types/                   # Global TypeScript types
```

## API Layer Architecture

The project uses a centralized API client with typed endpoints:

```typescript
// lib/api/client.ts - Main API client with retry logic and interceptors
// lib/api/endpoints/ - Domain-specific API functions
// lib/api/errors.ts - Structured error classes
// lib/api/types.ts - API type definitions
```

**Usage Pattern**:
```typescript
// Use the centralized API client
import { api } from '@/lib/api';

const batchData = await api.bioprocess.getBatch(batchId);
```

## Validation System

All data validation is handled through Zod schemas in `src/lib/validation/`:

- `bioprocess.schema.ts` - Core bioprocessing entities
- `measurement.schema.ts` - Scientific measurement validation
- `common.schema.ts` - Shared validation patterns
- `equipment.schema.ts` - Equipment tracking schemas
- `user.schema.ts` - Authentication and team management
- `project.schema.ts` - Project and data library schemas
- `report.schema.ts` - Reporting system schemas
- `file-upload.schema.ts` - Secure file handling

## Testing Standards

- **Location**: All tests alongside their source files or in `__tests__` directories
- **Naming**: `*.test.ts` or `*.test.tsx`
- **Setup**: Vitest with happy-dom environment
- **Coverage**: Aim for >80% coverage on critical paths
- **Integration**: Test API integration with proper mocking

```typescript
// Example test structure
describe('BioprocessChart', () => {
  it('renders chart with valid data', () => {
    // Test implementation
  });
});
```

## Performance Monitoring

The project includes comprehensive performance testing tools:

- **Development**: `npm run perf:dev` - Test current development build
- **Comparison**: `npm run perf:compare` - Compare with main branch
- **Production**: `npm run perf` - Analyze production build
- **Results**: Stored in `scripts/performance/results/`

## Component Development

### Creating New Features

1. Create feature directory in `src/features/[feature-name]/`
2. Add feature-specific components in `components/`
3. Add data fetching logic in `lib/`
4. Create Zod schemas for any new data types
5. Add error boundaries around feature components
6. Write tests for critical functionality

### Adding UI Components

1. Use shadcn/ui for new UI primitives: `npx shadcn@latest add [component]`
2. Create custom components in `src/components/ui/` if needed
3. Follow Tailwind CSS patterns for styling
4. Ensure accessibility with proper ARIA attributes

### Data Fetching Pattern

```typescript
// 1. Create Zod schema in lib/validation/
export const NewDataSchema = z.object({
  id: z.string(),
  name: z.string(),
});

// 2. Add API endpoint in lib/api/endpoints/
export const newDataEndpoint = {
  get: (id: string) => api.get(`/data/${id}`, { schema: NewDataSchema }),
};

// 3. Use in component with proper error handling
export async function DataComponent({ id }: { id: string }) {
  try {
    const data = await api.newData.get(id);
    return <DataView data={data} />;
  } catch (error) {
    throw error; // Let error boundary handle it
  }
}
```

## Environment Setup

Ensure you have:
- Node.js 18+ 
- npm 9+

Run these commands to get started:
```bash
npm install
npm run dev
```

For troubleshooting development server issues:
```bash
rm -rf node_modules .next package-lock.json
npm cache clean --force
npm install
```

## Key Principles

1. **Server-first**: Default to Server Components
2. **Type-safe**: No `any` types, use Zod for runtime validation
3. **Error-resilient**: Error boundaries at feature level
4. **Performance-aware**: Monitor bundle size and runtime performance
5. **Accessible**: Follow WCAG guidelines
6. **Maintainable**: Clear separation of concerns and consistent patterns

## IMPORTANT: Task Tracking

**ALWAYS UPDATE THE `.claude/TODO.md` FILE TO REFLECT YOUR PROGRESS**

When working on any tasks:
1. Mark completed items with ☒ 
2. Update in-progress items appropriately
3. Add new discovered tasks as needed
4. Commit TODO updates with your work

This ensures continuity between Claude Code sessions and clear progress tracking.