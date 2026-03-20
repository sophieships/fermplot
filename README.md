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

3. **Access the application**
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

The frontend includes comprehensive performance testing tools for measuring Core Web Vitals and bundle optimization.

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
- **📝 Task Tracking**: [`.agents/TODO.md`](.agents/TODO.md) and [`.claude/TODO.md`](.claude/TODO.md)
- **🔍 Project Discovery**: Run `bash scripts/discover.sh` for current project state

## License

MIT – see `LICENSE` for details

## Support

For issues and questions, please use the GitHub issue tracker.
