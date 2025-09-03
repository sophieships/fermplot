# fermPlot - Claude Code Development Guide

This guide provides comprehensive instructions for Claude Code instances working on the fermPlot platform. It covers the full-stack architecture, development patterns, and conventions.

## Project Overview

FermPlot is a web-based bioprocess data analysis platform for scientists and engineers in biotechnology. The platform processes complex CSV files with multiple time-series measurements at different sampling frequencies and stores the parsed data in a database. Users can then visualize and analyze all of their data in one place.

## Repository Structure

```
fermplot-redesign/
├── frontend/          # Next.js application (TypeScript)
│   ├── src/          # Source code
│   ├── public/       # Static assets
│   └── scripts/      # Performance testing tools
├── backend/          # FastAPI application (Python)
│   ├── app/          # Application code
│   ├── sample-data/  # Sample bioprocess CSV files for testing
│   └── tests/        # Backend tests
├── docker/           # Docker configurations
├── docs/             # Project documentation
└── .claude/          # Claude Code specific files
    ├── implementation-plan.md  # Development roadmap
    ├── MVP_ARCHITECTURE.md     # Technical architecture
    └── TODO.md                 # Task tracking
```

## Technology Stack

### Frontend (Located in `frontend/`)
- **Framework**: Next.js 15 with App Router, React 19
- **Language**: TypeScript (strict mode enabled)
- **Styling**: Tailwind CSS 4 with next-themes for dark mode
- **UI Components**: shadcn/ui (Radix UI primitives)
- **Charts**: ECharts 5.6.0 via echarts-for-react 3.0.2
- **Data Grid**: AG-Grid Community Edition
- **Data Validation**: Zod schemas
- **Testing**: Vitest with happy-dom
- **Build Tool**: Turbopack (development)

### Backend (Located in `backend/`)
- **Status**: Directory structure created, implementation pending
- **Planned Framework**: FastAPI
- **Planned Database**: SQLAlchemy with SQLite (PostgreSQL ready)
- **Planned Data Processing**: pandas, numpy, scipy

## Development Commands

### Frontend Development
```bash
cd frontend

# Install dependencies
npm install

# Development server (port 3000)
npm run dev

# Production build
npm run build

# Linting
npm run lint

# Testing
npm run test         # Run tests with watch
npm run test:ui      # Run with UI
npm run test:run     # Single run for CI

# Performance testing (from frontend directory)
npm run perf         # Production analysis
npm run perf:dev     # Development test
npm run perf:compare # Compare with main branch
```

### Backend Development
```bash
cd backend

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies (when requirements.txt exists)
pip install -r requirements.txt

# Run development server (when main.py exists)
uvicorn app.main:app --reload --port 8000
```

## Frontend Architecture

### Directory Structure
```
frontend/src/
├── app/                     # Next.js App Router pages
│   ├── (dashboard)/        # Route group for dashboard pages
│   │   ├── analytics/      # Analytics page with demo data
│   │   ├── data-library/   # Data library page
│   │   ├── equipment/      # Equipment tracking page
│   │   ├── projects/       # Projects management page
│   │   ├── reports/        # Reports page with AG-Grid
│   │   ├── team/           # Team management page
│   │   └── upload/         # File upload page
│   ├── globals.css         # Global styles
│   ├── layout.tsx          # Root layout with providers
│   └── page.tsx            # Landing page
├── components/
│   ├── ui/                 # shadcn/ui components
│   ├── modals/             # Dialog components
│   └── *.tsx               # Shared components
├── features/               # Feature-specific code
│   └── [feature]/
│       ├── components/     # Feature components
│       └── lib/            # Feature utilities
├── hooks/                  # Custom React hooks
└── lib/
    ├── api/               # API client architecture
    ├── validation/        # Zod schemas
    └── utils.ts           # Utilities
```

### Key Patterns

#### 1. Server Components by Default
```typescript
// Default: Server Component
export default async function Page() {
  const data = await fetch(...);
  return <Component data={data} />;
}

// Only use client when needed
"use client";
export function InteractiveComponent() {
  const [state, setState] = useState();
  return <div onClick={() => setState(...)}>...</div>;
}
```

#### 2. Type Safety
- No `any` types allowed
- All external data validated with Zod
- Explicit interfaces for all data structures

#### 3. Error Boundaries
Each feature wrapped in error boundaries to prevent cascade failures

#### 4. File Naming Conventions
- Components: `component-name.tsx` (kebab-case file, PascalCase export)
- Hooks: `use-hook-name.ts`
- Types: `[domain].types.ts`
- Schemas: `[domain].schema.ts`

## Backend Architecture

### Directory Structure
```
backend/
├── app/
│   ├── api/           # API endpoints
│   ├── core/          # Business logic
│   ├── db/            # Database configuration
│   ├── models/        # SQLAlchemy models
│   ├── schemas/       # Pydantic schemas
│   └── main.py        # FastAPI application
├── tests/             # pytest tests
└── requirements.txt   # Python dependencies
```

### Data Processing Pipeline (Planned)
1. CSV upload with multiple time columns
2. Pandas processing for different sampling frequencies
3. SQLite storage with proper indexing
4. JSON API responses for frontend

### API Endpoints (Planned)
- `POST /api/upload` - Upload CSV file
- `GET /api/data/{file_id}` - Retrieve processed data
- `POST /api/analyze/{file_id}` - Run analysis
- `GET /api/export/{file_id}` - Export results

## Bioprocess Data Handling

### CSV Structure Support
The platform handles complex bioprocess CSV files with:
- Multiple time columns for different measurement frequencies
- Online sensors (DO, pH, Temperature) at ~0.02h intervals
- Offline measurements (OD 600, Product) at ~4h intervals
- Automatic time column detection and grouping
- Unit extraction from column headers

### Sample Data Location
Test data available in `backend/sample-data/`:
- synthetic_data_01.csv through synthetic_data_06.csv
- Each file contains multi-frequency time series data

## Commit Hygiene

### When to Commit
- **Commit early and often** - small, frequent commits
- **One logical change per commit** - atomic commits
- **Don't commit broken code** to main branches
- **Test before committing**

### Commit Message Structure
```
<type>(<scope>): <subject>

<body>

<footer>
```

### Subject Line Rules
- **Keep under 50 characters**
- **Use imperative mood** ("Add feature" not "Added feature")
- **No period at the end**
- **Capitalize first letter**

### Conventional Commits Types
- `feat:` - New features
- `fix:` - Bug fixes
- `docs:` - Documentation changes
- `style:` - Code style changes (formatting, etc.)
- `refactor:` - Code refactoring without functional changes
- `test:` - Adding or updating tests
- `chore:` - Build process, dependencies, tooling

### Examples

#### Good Commits
```
feat(auth): add OAuth2 integration
fix(parser): handle edge case with empty strings
docs(api): update endpoint documentation
refactor(utils): extract common validation logic
```

#### Bad Commits
```
fixed stuff
WIP
updated files
More changes
```

### Message Body Best Practices
- Explain the "why" not just the "what"
- Wrap at 72 characters
- Reference issues, when relevant: `Closes #123` or `Fixes #456`
- For breaking changes: `BREAKING CHANGE: description`

### Quick Reference
- Each commit = one logical change
- Clear, descriptive messages
- Link to issues when relevant
- Test before committing

## Development Workflow

### Task Tracking
Update `.claude/TODO.md` to track progress:
- ☐ Pending task
- ☒ Completed task
- Document any blockers or issues discovered

## Testing Guidelines

### Frontend Testing
- Framework: Vitest with happy-dom
- Location: `frontend/src/**/__tests__/` or `*.test.ts(x)` files
- Run: `cd frontend && npm run test`

### Backend Testing (When Implemented)
- Framework: pytest
- Location: `backend/tests/`
- Run: `cd backend && pytest`

## Environment Setup

### Prerequisites
- Node.js 18+ and npm 9+
- Python 3.9+ (for backend)
- Git

### Quick Start
```bash
# Clone repository
git clone [repository-url]
cd fermplot-redesign

# Frontend setup
cd frontend
npm install
npm run dev

# Backend setup (when implemented)
cd ../backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### Troubleshooting Frontend
```bash
# Clear cache and reinstall
rm -rf node_modules .next package-lock.json
npm cache clean --force
npm install
```

## Development Principles

1. **Server-First Architecture**: Use Next.js Server Components by default
2. **Type Safety**: No `any` types, validate all external data
3. **Error Resilience**: Error boundaries at feature level
4. **Performance**: Monitor with built-in performance tools
5. **Accessibility**: Follow WCAG guidelines
6. **Code Quality**: Maintain consistent patterns and conventions