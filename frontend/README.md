# Frontend - FermPlot

Next.js 15 frontend application for the FermPlot bioprocess data analysis platform.

## Tech Stack

- **Framework**: [Next.js 15](https://nextjs.org/) with App Router
- **Language**: TypeScript (strict mode)
- **UI Library**: [shadcn/ui](https://ui.shadcn.com/) with Radix UI primitives
- **Styling**: [Tailwind CSS](https://tailwindcss.com/) v4 with next-themes
- **Charts**: [Apache ECharts](https://echarts.apache.org/) via echarts-for-react
- **Data Grid**: [AG-Grid Community](https://www.ag-grid.com/)
- **Data Validation**: [Zod](https://zod.dev/) schemas
- **Testing**: [Vitest](https://vitest.dev/) with happy-dom
- **Icons**: Tabler Icons and Lucide React

## Quick Start

### Using Bun (Recommended)

Bun provides significantly faster package installation and script execution (2-3x faster than npm).

```bash
# Install Bun if not already installed
curl -fsSL https://bun.sh/install | bash

# Or with Homebrew
brew install oven-sh/bun/bun

# Install dependencies
bun install

# Start development server
bun run dev

# Open http://localhost:3100
```

### Using npm (Alternative)

```bash
npm install
npm run dev
open http://localhost:3100
```

## Available Scripts

| Script | Bun Command | npm Command | Description |
|--------|-------------|-------------|-------------|
| Dev server | `bun run dev` | `npm run dev` | Start dev server with Turbopack |
| Build | `bun run build` | `npm run build` | Production build |
| Bundle analyze | `bun run build:analyze` | `npm run build:analyze` | Build with bundle analyzer |
| Start | `bun run start` | `npm run start` | Start production server |
| Lint | `bun run lint` | `npm run lint` | Run ESLint |
| Typecheck | `bun run typecheck` | `npm run typecheck` | Run TypeScript without emit |
| Check | `bun run check` | `npm run check` | Run Biome formatting/lint checks |
| Format | `bun run format` | `npm run format` | Format with Biome |

> **Production builds run under Node, not Bun.** The table above compares package
> managers; it is not a statement about the build runtime. CI and
> `docker/frontend/Dockerfile` both invoke
> `node node_modules/next/dist/bin/next build`, because `bun run build` compiles
> the whole build under Bun (see #440, #450). Use the Node form when reproducing
> a CI or image build locally.
| Test (watch) | `bun run test` | `npm run test` | Run tests in watch mode |
| Test UI | `bun run test:ui` | `npm run test:ui` | Run tests with Vitest UI |
| Test (CI) | `bun run test:run` | `npm run test:run` | Run tests once (CI mode) |
| Perf analyze | `bun run perf` | `npm run perf` | Analyze production performance |
| Perf dev | `bun run perf:dev` | `npm run perf:dev` | Run dev performance tests |
| Perf compare | `bun run perf:compare` | `npm run perf:compare` | Compare with main branch |

## Project Structure

```
frontend/src/
├── app/              # Next.js App Router pages
├── components/       # Shared UI components
├── features/         # Feature-specific code
├── hooks/           # Custom React hooks
└── lib/             # API client, validation, utilities
```

For detailed structure: `tree frontend/src -I 'node_modules|.next'`

## Development Patterns

### 1. Server Components by Default

```typescript
// Default: Server Component
export default async function Page() {
  // Server-side data fetching
  const data = await fetchData();
  return <Component data={data} />;
}

// Only use client when needed for interactivity
"use client";
export function InteractiveComponent() {
  const [state, setState] = useState();
  return <div onClick={() => setState(...)}>...</div>;
}
```

### 2. Type Safety Requirements

- **No `any` types** - Use proper TypeScript typing
- **Validate API data** - All external data must use Zod schemas
- **Explicit interfaces** - Define clear contracts for props and data

```typescript
// Good: Typed component props
interface ComponentProps {
  data: BioprocessData;
  onSelect: (id: string) => void;
}

// Good: Zod validation for API responses
const ApiResponseSchema = z.object({
  id: z.string(),
  timestamp: z.coerce.date(),
  measurements: z.array(MeasurementSchema)
});
```

### 3. File Naming Conventions

- **Components**: `component-name.tsx` (kebab-case file, PascalCase export)
- **Pages**: `page.tsx` (App Router convention)
- **Hooks**: `use-hook-name.ts`
- **Types**: `[domain].types.ts`
- **Schemas**: `[domain].schema.ts`

### 4. Error Boundaries

Each feature is wrapped in error boundaries to prevent cascade failures:

```typescript
// Feature-level error boundary
<FeatureErrorBoundary featureName="analytics">
  <AnalyticsView />
</FeatureErrorBoundary>
```

### 5. API Client Pattern

Use the centralized API client in `lib/api/`:

```typescript
import { runsAPI } from '@/lib/api';

// Good: Use typed API methods
const data = await runsAPI.getData(runId);

// Good: Handle errors with the API client's built-in error handling
try {
  const result = await runsAPI.get(runId);
} catch (error) {
  // Error is properly typed and handled
}
```

## Key Features

### Dashboard Layout
- Collapsible sidebar navigation
- Responsive design for mobile and desktop
- Dark/light theme support with system detection

### Data Visualization
- **ECharts integration** for time-series bioprocess data
- **AG-Grid** for tabular data display
- Backend-backed run data charts for uploaded experiments

### Performance Monitoring
- Built-in performance testing tools in `scripts/performance/`
- Bundle size analysis with `npm run build:analyze`
- Production-build performance and network checks

### Testing Strategy
- **Component tests** with Vitest and happy-dom
- **API client tests** with comprehensive mocking
- **Schema validation tests** for data integrity

## Current Product Surface

The frontend has backend-backed upload, runs list/detail/data/events, metric-library management, file-level analytics flows, curation panels, mapping review, and sparse run comparison.

Endpoint clients exported from `src/lib/api/index.ts` and files in `src/lib/api/endpoints/` are backend-backed. Projects, equipment, reports, and team are planned/unavailable surfaces hidden from navigation by default; setting `NEXT_PUBLIC_SHOW_PLANNED_SURFACES=true` exposes their direct Coming Soon pages without adding fake backend actions.

## Development Workflow

1. **Feature Development**
   - Create feature branch from main
   - Develop in `src/features/[feature-name]/`
   - Write tests alongside components
   - Use proper TypeScript typing throughout

2. **Testing**
   ```bash
   npm run test        # Watch mode during development
   npm run test:run
   npm run test:ui
   ```

3. **Performance**
   ```bash
   npm run perf:dev
   npm run perf:compare # Compare with main
   ```

4. **Code Quality**
   ```bash
   npm run lint
   npm run typecheck
   npm run check
   npm run build
   ```

## Configuration Files

- **`next.config.ts`**: Next.js configuration with proxying to backend
- **`tsconfig.json`**: TypeScript configuration (strict mode)
- **`vitest.config.ts`**: Vitest testing configuration
- **`eslint.config.mjs`**: ESLint configuration with Next.js and Unicorn rules
- **`components.json`**: shadcn/ui configuration
- **`postcss.config.mjs`**: PostCSS configuration for Tailwind

## Environment Setup

### Prerequisites
- **Bun** (recommended): Latest version from https://bun.sh
- **Node.js** (alternative): 18.0 or higher with npm 9.0 or higher

### Development Setup with Bun (Recommended)
```bash
cd frontend
bun install
bun run dev

# In another terminal, start backend (if needed)
cd ../backend
# Follow backend setup instructions
```

### Development Setup with npm (Alternative)
```bash
cd frontend
npm install
npm run dev

# In another terminal, start backend (if needed)
cd ../backend
# Follow backend setup instructions
```

### Environment Variables

The frontend uses Next.js rewrites to proxy API requests to the backend. No environment variables are required for basic development.

```typescript
// next.config.ts handles API proxying
rewrites: async () => [
  {
    source: '/api/:path*',
    destination: 'http://localhost:8100/api/:path*'
  }
]
```

## Troubleshooting

### Common Issues

1. **Build failures**
   ```bash
   # Clear Next.js cache
   rm -rf .next
   npm run build
   ```

2. **Dependency issues**
   ```bash
   # Clean install
   rm -rf node_modules package-lock.json
   npm cache clean --force
   npm install
   ```

3. **TypeScript errors**
   ```bash
   # Check for type issues
   npx tsc --noEmit
   ```

4. **Performance issues**
   ```bash
   # Analyze bundle size
   npm run build:analyze
   
   # Run performance tests
   npm run perf:dev
   ```

### Debugging

- Use React Developer Tools browser extension
- Enable Vitest UI for test debugging: `npm run test:ui`
- Check Next.js build analysis for bundle size issues
- Use the performance monitoring tools for runtime analysis

## Contributing

1. Follow the established patterns and conventions
2. Write tests for new components and features
3. Ensure TypeScript strict mode compliance
4. Test performance impact with `npm run perf:compare`
5. Follow commit standards in [`../README.md`](../README.md#contributing) and [`CLAUDE.md`](../CLAUDE.md#commit-standards)
