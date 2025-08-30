# Frontend Guidelines Adherence Plan

## Executive Summary

This document provides a comprehensive analysis of the FermPlot codebase against the established frontend guidelines, along with a systematic implementation plan for addressing gaps.

## Current State Analysis

### ✅ Implemented Best Practices

1. **Server-First Architecture** ✅
   - Status: FULLY IMPLEMENTED
   - Evidence: Default server components, 'use client' only where needed
   - Examples: `src/app/(dashboard)/analytics/page.tsx`, `src/features/analytics/analytics-view.tsx`

2. **Type Safety First** ✅
   - Status: FULLY IMPLEMENTED
   - Evidence: No 'any' types found, strong TypeScript usage throughout
   - Examples: `BioprocessRow` interface, typed component props

3. **File Naming Conventions** ✅
   - Status: FULLY IMPLEMENTED
   - Evidence: All files use kebab-case, components export PascalCase
   - Examples: `bioprocess-grid.tsx` exports `BioprocessGrid`

4. **Suspense Boundaries for Data Fetching** ✅
   - Status: FULLY IMPLEMENTED
   - Evidence: Proper Suspense usage with loading skeletons
   - Examples: `analytics-view.tsx` lines 11-29

5. **Accessibility Standards** ⚠️
   - Status: PARTIALLY IMPLEMENTED
   - Evidence: Some ARIA labels present, but inconsistent
   - Gap: Missing systematic accessibility testing

6. **CSS Architecture** ✅
   - Status: FULLY IMPLEMENTED
   - Evidence: Tailwind with theme-aware classes
   - Examples: Uses `bg-background`, `text-foreground` pattern

### ❌ Missing Best Practices

1. **Feature Module Pattern** ⚠️
   - Status: PARTIALLY IMPLEMENTED
   - Current: Has `components/` and `lib/` but missing `types/` and `hooks/`
   - Gap: Need to restructure features with complete subdirectory pattern

2. **Error Boundaries at Feature Level** ❌
   - Status: NOT IMPLEMENTED
   - Evidence: No error.tsx files or ErrorBoundary components
   - Gap: Critical for production stability

3. **Data Validation at Boundaries** ❌
   - Status: NOT IMPLEMENTED
   - Evidence: Zod not installed, no validation schemas
   - Gap: Data used directly without runtime validation

4. **Performance Monitoring** ❌
   - Status: NOT IMPLEMENTED (commented out)
   - Evidence: `performance-monitor.tsx` exists but not used
   - Gap: No systematic performance tracking

### ❌ Missing Architecture Patterns

1. **State Management (TanStack Query + Zustand)** ❌
   - Status: NOT IMPLEMENTED
   - Current: Direct data fetching without caching
   - Gap: No query client or state management setup

2. **Testing Strategy** ❌
   - Status: NOT IMPLEMENTED
   - Evidence: No test files or testing framework
   - Gap: Zero test coverage

3. **API Layer Architecture** ❌
   - Status: NOT IMPLEMENTED
   - Current: Data fetching mixed with components
   - Gap: No centralized API client

4. **Real-time Updates** ❌
   - Status: NOT IMPLEMENTED
   - Gap: No SSE or WebSocket implementation

## Implementation Plan

### Git Branching Strategy

We'll use a feature branch approach with the following strategy:

```
main
├── feat/error-boundaries         (Phase 1)
├── feat/data-validation         (Phase 1)
├── feat/api-layer              (Phase 2)
├── feat/state-management       (Phase 2)
├── feat/testing-setup          (Phase 3)
├── feat/feature-restructure    (Phase 3)
└── feat/real-time-updates      (Phase 4)
```

**Branch Naming Convention:**
- `feat/` - New features
- `fix/` - Bug fixes
- `refactor/` - Code refactoring
- `test/` - Test additions
- `docs/` - Documentation updates

**Commit Message Format:**
```
<type>(<scope>): <subject>

<body>

<footer>
```

Types: feat, fix, refactor, test, docs, chore

### Phase 1: Critical Production Features (Week 1)

#### 1.1 Error Boundaries Implementation
**Branch:** `feat/error-boundaries`

Tasks:
- [ ] Create base `ErrorBoundary` component
- [ ] Add `error.tsx` to each route segment
- [ ] Create feature-specific error boundaries
- [ ] Add error logging service integration
- [ ] Test error cascade prevention

Files to create:
```
src/components/error-boundary.tsx
src/app/(dashboard)/error.tsx
src/app/(dashboard)/analytics/error.tsx
src/features/analytics/components/error-boundary.tsx
```

#### 1.2 Data Validation with Zod
**Branch:** `feat/data-validation`

Tasks:
- [ ] Install Zod: `npm install zod`
- [ ] Create validation schemas for all data types
- [ ] Add validation at data boundaries
- [ ] Create type inference from schemas
- [ ] Add form validation

Files to create:
```
src/lib/validation/
├── bioprocess.schema.ts
├── measurement.schema.ts
├── user.schema.ts
└── index.ts
```

### Phase 2: State Management & API Layer (Week 2)

#### 2.1 API Layer Architecture
**Branch:** `feat/api-layer`

Tasks:
- [ ] Create base API client class
- [ ] Implement error handling
- [ ] Add request/response interceptors
- [ ] Create endpoint functions
- [ ] Add automatic retry logic

Files to create:
```
src/lib/api/
├── client.ts
├── errors.ts
├── endpoints/
│   ├── bioprocess.ts
│   ├── analytics.ts
│   └── user.ts
└── types.ts
```

#### 2.2 State Management Setup
**Branch:** `feat/state-management`

Tasks:
- [ ] Install dependencies: `npm install @tanstack/react-query zustand`
- [ ] Setup QueryClient and provider
- [ ] Create query hooks for data fetching
- [ ] Create Zustand stores for UI state
- [ ] Migrate existing data fetching

Files to create:
```
src/lib/query/
├── client.tsx
├── queries/
│   └── use-bioprocess-data.ts
└── mutations/
    └── use-update-measurement.ts

src/stores/
├── ui.store.ts
└── dashboard.store.ts
```

### Phase 3: Testing & Feature Structure (Week 3)

#### 3.1 Testing Framework Setup
**Branch:** `feat/testing-setup`

Tasks:
- [ ] Install testing dependencies
- [ ] Configure Vitest
- [ ] Setup testing utilities
- [ ] Create initial test suites
- [ ] Add coverage reporting

Commands:
```bash
npm install -D vitest @testing-library/react @testing-library/jest-dom @testing-library/user-event jsdom @vitejs/plugin-react
```

Files to create:
```
vitest.config.ts
src/tests/setup.ts
src/features/analytics/components/__tests__/
```

#### 3.2 Feature Module Restructuring
**Branch:** `feat/feature-restructure`

Tasks:
- [ ] Create missing subdirectories in features
- [ ] Move types to dedicated files
- [ ] Create feature-specific hooks
- [ ] Update imports
- [ ] Create index.ts exports

Structure to implement:
```
src/features/analytics/
├── components/
├── hooks/
│   ├── use-bioprocess-filters.ts
│   └── use-chart-config.ts
├── lib/
├── types/
│   ├── analytics.types.ts
│   └── chart.types.ts
└── index.ts
```

### Phase 4: Advanced Features (Week 4)

#### 4.1 Performance Monitoring
**Branch:** `feat/performance-monitoring`

Tasks:
- [ ] Uncomment and enhance performance monitor
- [ ] Add React Profiler integration
- [ ] Create performance dashboard
- [ ] Add Web Vitals tracking
- [ ] Setup performance budgets

#### 4.2 Real-time Updates
**Branch:** `feat/real-time-updates`

Tasks:
- [ ] Implement SSE client
- [ ] Create real-time hooks
- [ ] Add automatic reconnection
- [ ] Integrate with TanStack Query
- [ ] Add optimistic updates

### Implementation Priority Matrix

| Feature | Impact | Effort | Priority | Timeline |
|---------|--------|--------|----------|----------|
| Error Boundaries | High | Low | P0 | Week 1 |
| Data Validation | High | Medium | P0 | Week 1 |
| API Layer | High | Medium | P1 | Week 2 |
| State Management | High | High | P1 | Week 2 |
| Testing Setup | Medium | Medium | P2 | Week 3 |
| Feature Restructure | Low | Low | P2 | Week 3 |
| Performance Monitoring | Medium | Low | P3 | Week 4 |
| Real-time Updates | Medium | High | P3 | Week 4 |

### Success Metrics

1. **Code Quality**
   - Zero runtime errors in production
   - 100% TypeScript coverage
   - No unvalidated external data

2. **Performance**
   - Initial load < 3s
   - TTI < 5s
   - No memory leaks

3. **Testing**
   - 80% code coverage
   - All critical paths tested
   - Zero failing tests

4. **Developer Experience**
   - Clear separation of concerns
   - Consistent patterns
   - Self-documenting code

### Next Steps

1. **Immediate Actions (Today)**
   - Create feature branches for Phase 1
   - Install required dependencies for Phase 1
   - Start with Error Boundaries implementation

2. **This Week**
   - Complete Phase 1 implementation
   - Create PR templates for consistency
   - Setup CI/CD for new testing framework

3. **Communication**
   - Share plan with team
   - Create tracking dashboard
   - Schedule weekly progress reviews

## Appendix: Implementation Templates

### Error Boundary Template
```typescript
// src/components/error-boundary.tsx
import { Component, ReactNode } from 'react';

interface Props {
  children: ReactNode;
  fallback: ReactNode;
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
    console.error('Error caught by boundary:', error, errorInfo);
    // Log to error reporting service
  }

  render() {
    if (this.state.hasError) {
      return this.props.fallback;
    }

    return this.props.children;
  }
}
```

### Zod Schema Template
```typescript
// src/lib/validation/bioprocess.schema.ts
import { z } from 'zod';

export const MeasurementSchema = z.object({
  id: z.string().uuid(),
  timestamp: z.string().datetime(),
  value: z.number(),
  unit: z.enum(['g/L', 'OD600', 'pH']),
  quality: z.enum(['good', 'suspect', 'bad']),
});

export const BioprocessBatchSchema = z.object({
  id: z.string().regex(/^BATCH-\d{4}-\d{3}$/),
  name: z.string(),
  startDate: z.string().datetime(),
  endDate: z.string().datetime().optional(),
  measurements: z.array(MeasurementSchema),
  metadata: z.record(z.string(), z.unknown()).optional(),
});

export type Measurement = z.infer<typeof MeasurementSchema>;
export type BioprocessBatch = z.infer<typeof BioprocessBatchSchema>;
```

### API Client Template
```typescript
// src/lib/api/client.ts
class APIClient {
  private baseURL: string;

  constructor() {
    this.baseURL = process.env.NEXT_PUBLIC_API_URL || '/api';
  }

  async request<T>(
    endpoint: string,
    options: RequestInit = {}
  ): Promise<T> {
    const response = await fetch(`${this.baseURL}${endpoint}`, {
      ...options,
      headers: {
        'Content-Type': 'application/json',
        ...options.headers,
      },
    });

    if (!response.ok) {
      throw new Error(`API Error: ${response.statusText}`);
    }

    return response.json();
  }
}

export const api = new APIClient();
```

---

This plan provides a systematic approach to bringing the FermPlot codebase into full compliance with frontend best practices. Each phase builds upon the previous one, ensuring a stable and maintainable implementation process.