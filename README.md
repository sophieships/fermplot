# FermPlot - Bioprocess Data Analysis Platform

A web-based platform for analyzing bioprocess data from fermentation experiments, designed for bioprocess scientists and engineers in biotechnology and biopharmaceutical development.

## Features

### Current Implementation

#### Implemented Product Surface
- **CSV Upload and Ingestion**: Authenticated CSV upload with MIME validation, durable source-file storage, run creation or attachment, checksum deduplication, optional reprocessing, timezone handling, and audit logging.
- **Run-Centric Views**: Backend-backed runs list, run detail, run time-series data, and run events.
- **Metric Library**: Metric list/detail/create/update/delete/review/history/resolve flows with qualifier-aware metric codes and revision snapshots.
- **Data Retrieval and Analysis**: File-level data retrieval, interpolation, normalized-data reads, and growth/yield/peak analysis endpoints.
- **Audit and Auth Foundations**: API-key based service-principal authentication, role resolution, rate limits, audit-log listing/export, and hash-chain verification.

#### Frontend Surface
- **Dashboard Layout**: Sidebar navigation, responsive layout, and dark mode support.
- **Runs**: Backend-backed runs table, run detail page, run data chart, events tab, export, and compare entry points.
- **Upload**: Backend-backed upload flow with timezone and metric-resolution support.
- **Analytics and Comparison**: File-level analytics can use uploaded data. Run comparison is backend-backed through the sparse `/api/runs/compare` contract.
- **Data Library**: Metric-library management is implemented inside the data-library area.
- **Planned Surfaces**: Projects, equipment, reports, and team remain unavailable unless `NEXT_PUBLIC_SHOW_PLANNED_SURFACES=true`; their direct routes render clear planned/unavailable pages and do not call backend routes.

#### Developer Features
- **Performance Tooling**: Bundle/network/performance scripts for regression checks. Current scripts are useful engineering signals, not formal Core Web Vitals conformance evidence.
- **Type Safety**: TypeScript implementation with Zod validation on backend-backed API clients.
- **Error Boundaries**: Graceful error handling at component and feature boundaries.

## Technology Stack

### Frontend
- **Framework**: [Next.js 15](https://nextjs.org/) with App Router
- **Language**: [TypeScript](https://www.typescriptlang.org/)
- **UI Library**: [shadcn/ui](https://ui.shadcn.com/) with Radix UI
- **Styling**: [Tailwind CSS](https://tailwindcss.com/)
- **Charts**: [Apache ECharts](https://echarts.apache.org/)
- **Data Grid**: [AG-Grid Community](https://www.ag-grid.com/)
- **Validation**: [Zod](https://zod.dev/)

### Backend
- **API Framework**: [FastAPI](https://fastapi.tiangolo.com/) (Python)
- **Database**: SQLAlchemy with PostgreSQL
- **Data Processing**: pandas, numpy, scipy
- **Server**: Uvicorn with async support

## Getting Started

### Prerequisites
- Docker and Docker Compose
- Git

### Secrets

Environment secrets (`.env`) are managed via the private [`sophieships/dev-secrets`](https://github.com/sophieships/dev-secrets) repo using SOPS + age encryption. After cloning, run `bootstrap.sh` from that repo to decrypt and place `.env` files. See `.env.example` for the expected variables.

### Quick Start (Full Stack)

1. **Clone the repository**
   ```bash
   git clone [repository-url]
   cd fermplot-redesign
   ```

2. **Set up secrets** (see [Secrets](#secrets) above)

3. **Start the full stack**
   ```bash
   # Development environment (recommended)
   docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d --build
   ```

4. **Access the application**
   - Frontend: http://localhost:3100
   - Backend API: http://localhost:8100
   - API Documentation: http://localhost:8100/docs

### Individual Development

For detailed setup instructions for individual components:

- **Frontend Only**: See [`frontend/README.md`](frontend/README.md)
- **Backend Only**: See [`backend/README.md`](backend/README.md) 
- **Docker Operations**: See [`docker/README.md`](docker/README.md)

## Development

For development commands and workflows:

- **Frontend Development**: See [`frontend/README.md`](frontend/README.md) - Build, test, and performance scripts
- **Backend Development**: See [`backend/README.md`](backend/README.md) - API development and testing
- **Docker Operations**: See [`docker/README.md`](docker/README.md) - Container management and deployment
- **Project Discovery**: Run `bash scripts/discover.sh` to explore current project state
- **v0.1 Release Readiness**: See [`docs/v0-1-release-readiness.md`](docs/v0-1-release-readiness.md) - Schema baseline, release checklist, and happy path
- **v0.2 Synthetic Data**: See [`docs/v0-2-synthetic-data.md`](docs/v0-2-synthetic-data.md) - deterministic fixtures for quality rules, derived metrics, and comparison UI
- **Company-Scale Synthetic Data**: See [`docs/company-scale-synthetic-data.md`](docs/company-scale-synthetic-data.md) - generated 1,000-run demo corpus and loader
- **Workspace Demo Runbook**: See [`docs/workspace-demo-runbook.md`](docs/workspace-demo-runbook.md) - guarded local acceptance, persona switching, and reproducible demo rebuild

### Git Hooks

Enable the repository-managed hooks after cloning:

```bash
git config core.hooksPath .githooks
```

The pre-commit hook runs `gitleaks` on staged changes (required — install via [gitleaks](https://github.com/gitleaks/gitleaks#installing)) and keeps `AGENTS.md` synced with `CLAUDE.md`.

If you previously used the `pre-commit` framework, uninstall the old hook: `pre-commit uninstall`.

### Project Structure

For current project structure: `bash scripts/discover.sh structure`

- **`frontend/`** - Next.js application with TypeScript
- **`backend/`** - FastAPI service with Python
- **`docker/`** - Docker configurations for deployment
- **`docs/`** - Project documentation

## Performance Testing

The frontend includes performance scripts for bundle, network, and runtime checks. They are useful for regression detection, but the current production analysis script approximates some browser metrics and should not be used as formal Core Web Vitals evidence.

For detailed performance testing documentation: [`frontend/scripts/performance/README.md`](frontend/scripts/performance/README.md)

## Operations

For Docker deployment, monitoring, troubleshooting, and resource management: [`docker/README.md`](docker/README.md)

## Commit Standards

### Commit Structure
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

### Commit Types
- `feat:` - New features
- `fix:` - Bug fixes
- `docs:` - Documentation changes
- `style:` - Code style changes (formatting, etc.)
- `refactor:` - Code refactoring without functional changes
- `test:` - Adding or updating tests
- `chore:` - Build process, dependencies, tooling

### Examples
```bash
# Good commits
feat(auth): add OAuth2 integration
fix(parser): handle edge case with empty strings
docs(api): update endpoint documentation
refactor(utils): extract common validation logic

# Bad commits
fixed stuff
WIP
updated files
More changes
```

### Best Practices
- **One logical change per commit** - atomic commits
- **Test before committing** - don't break builds
- **Explain the "why"** in commit body when needed
- **Reference issues** when relevant: `Closes #123` or `Fixes #456`

## Contributing

### Development Workflow

1. Create a feature branch from `main`
2. Make your changes, commiting as you go based on the commit standards in ([Commit Standards](README.md#commit-standards))
3. Write/update tests as needed
4. Ensure all tests pass
5. Submit a pull request

### Code Standards

- **TypeScript**: Strict mode enforced
- **Linting**: ESLint configuration must pass
- **Testing**: Write tests for new functionality
- **Commit Standards**: Follow conventional commits - see ([Commit Standards](README.md#commit-standards))


## Documentation

### For Developers
- **🚀 Quick Start**: This README for project setup
- **⚛️ Frontend Development**: [`frontend/README.md`](frontend/README.md) - Next.js setup, patterns, and commands
- **🐍 Backend Development**: [`backend/README.md`](backend/README.md) - FastAPI setup and development
- **🐳 Docker Operations**: [`docker/README.md`](docker/README.md) - Complete deployment guide
- **⚡ Performance Testing**: [`frontend/scripts/performance/README.md`](frontend/scripts/performance/README.md) - Performance analysis tools

### For API Integration
- **🔌 API Documentation**: [`backend/docs/API.md`](backend/docs/API.md) - Complete API reference with examples

### For AI Agents
- **🤖 Agent Development Guides**: [`AGENTS.md`](AGENTS.md) and [`CLAUDE.md`](CLAUDE.md) - Patterns, principles, and discovery methods
- **🔍 Project Discovery**: Run `bash scripts/discover.sh` for current project state
- **📐 Locked Contracts**: [`docs/contracts/`](docs/contracts/) - Current metric identity and measurement read/write decisions

## License

MIT – see `LICENSE` for details

## Support

For issues and questions, please use the GitHub issue tracker.
