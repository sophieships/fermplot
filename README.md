# FermPlot - Bioprocess Data Analysis Platform

A web-based platform for analyzing bioprocess data from fermentation experiments, designed for bioprocess scientists and engineers in biotechnology and biopharmaceutical development.

## Features

### Current Implementation

#### User Interface
- **Dashboard Layout**: Sidebar navigation with collapsible menu
- **Dark Mode Support**: System-aware theme switching
- **Responsive Design**: Mobile and desktop optimized

#### Data Visualization
- **Interactive Charts**: ECharts-based visualization for time-series data
- **Data Grid**: AG-Grid integration for tabular data display
- **Demo Data**: Sample bioprocess datasets for testing

#### Application Pages
- **Analytics**: Data visualization with ECharts
- **Upload**: File upload interface (UI only)
- **Reports**: Tabular data display with AG-Grid
- **Data Library**: Dataset management interface
- **Projects**: Project organization interface
- **Equipment**: Equipment tracking interface
- **Team**: Team management interface

#### Developer Features
- **Performance Monitoring**: Built-in performance testing tools
- **Type Safety**: Full TypeScript implementation with Zod validation
- **Error Boundaries**: Graceful error handling at component level

## Technology Stack

### Frontend
- **Framework**: [Next.js 15](https://nextjs.org/) with App Router
- **Language**: [TypeScript](https://www.typescriptlang.org/)
- **UI Library**: [shadcn/ui](https://ui.shadcn.com/) with Radix UI
- **Styling**: [Tailwind CSS](https://tailwindcss.com/)
- **Charts**: [Apache ECharts](https://echarts.apache.org/)
- **Data Grid**: [AG-Grid Community](https://www.ag-grid.com/)
- **Validation**: [Zod](https://zod.dev/)

### Backend (Planned)
- **API Framework**: FastAPI (Python)
- **Database**: SQLite (PostgreSQL ready)
- **Data Processing**: pandas, numpy

## Getting Started

### Prerequisites
- Node.js 18.0 or higher
- npm 9.0 or higher
- Git

### Installation

1. **Clone the repository**
   ```bash
   git clone [repository-url]
   cd fermplot-redesign
   ```

2. **Install frontend dependencies**
   ```bash
   cd frontend
   npm install
   ```

3. **Start development server**
   ```bash
   npm run dev
   ```

4. **Open application**
   Navigate to [http://localhost:3000](http://localhost:3000)

### Backend Setup
The backend FastAPI service is available in `backend/` and can be run via Docker Compose.

Quick start with Docker (Compose):

```bash
# From the repo root
# Development (hot reload, bind mounts)
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build

# Production-like (optimized runner, no bind mounts, with nginx)
docker compose -f docker-compose.base.yml -f docker-compose.prod.yml up -d --build
```

Environment configuration:
- `DATABASE_URL`: Database connection string (default: `sqlite:///./data/fermplot.db`)
- `UPLOAD_DIR`: Directory for uploaded files (default: `/app/uploads` in container)
- `ALLOWED_ORIGINS`: Comma-separated CORS origins (default: `http://localhost:3000`)

The frontend proxies `/api/*` requests to the backend via Next.js rewrites; no backend URL needs to be baked at build time.

## Development

### Available Scripts

Run these commands from the `frontend/` directory:

```bash
# Development
npm run dev          # Start development server with Turbopack
npm run build        # Create production build
npm run start        # Start production server
npm run lint         # Run ESLint

# Testing
npm run test         # Run tests in watch mode
npm run test:ui      # Run tests with UI
npm run test:run     # Run tests once (CI mode)

# Performance
npm run perf         # Analyze production performance
npm run perf:dev     # Test development performance
npm run perf:compare # Compare with main branch
```

### Project Structure

```
fermplot-redesign/
├── frontend/           # Next.js application
│   ├── src/           # Source code
│   ├── public/        # Static assets
│   └── scripts/       # Build and test scripts
├── backend/           # FastAPI service
│   └── sample-data/   # Sample CSV files for testing
└── docs/              # Documentation
```

## Performance Testing

The project includes automated performance testing tools.

### Quick Performance Check

From the `frontend/` directory:

```bash
# Compare current branch with main
npm run perf:compare

# Test current development build
npm run perf:dev
```

Performance results are saved in `frontend/scripts/performance/results/`.

### Metrics Tracked
- Total page load time
- First Contentful Paint
- DOM Content Loaded
- Bundle size analysis

## Operations

### Resource Limits (Guidance)
For local Compose (non‑Swarm), enforce limits cautiously using Docker run‑time flags or Compose v2 fields (for example, `mem_limit`, `cpus`). Right‑size based on profiling rather than arbitrary values. Recommended starting points:
- Backend: `cpus: 0.5` and `mem_limit: 512m`
- Frontend: `cpus: 0.5` and `mem_limit: 512m`

Adjust after observing typical memory/CPU usage under expected load.

## Contributing

### Development Workflow

1. Create a feature branch from `main`
2. Make your changes
3. Write/update tests as needed
4. Ensure all tests pass
5. Submit a pull request

### Code Style

- TypeScript with strict mode
- ESLint configuration enforced
- Prettier for formatting
- Conventional commits

### Commit Convention

```
feat: add new feature
fix: resolve bug
docs: update documentation
refactor: code restructuring
test: add or update tests
chore: maintenance tasks
```

Suggested atomic commit prefixes for clarity (examples):
```
feat(auth): add OAuth2 integration
fix(parser): handle edge case with empty strings
docs(api): update endpoint documentation
style(components): fix indentation in header
refactor(utils): extract common validation logic
test(auth): add integration tests for login flow
chore(deps): update React to v18.2.0
```

## Data Format

### Supported CSV Structure

The platform processes bioprocess CSV files with:
- Multiple time columns for different sampling frequencies
- Measurement columns with units in headers (e.g., "DO (%)", "OD 600")
- Sparse and dense time series data

Sample data files are available in `backend/sample-data/`.

## Documentation

- **Development Guide**: See `CLAUDE.md` for detailed development instructions
- **Architecture**: See `.claude/MVP_ARCHITECTURE.md` for technical architecture
- **Implementation Plan**: See `.claude/implementation-plan.md` for roadmap

## License

[License Type] - See LICENSE file for details

## Support

For issues and questions, please use the GitHub issue tracker.
