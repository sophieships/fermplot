#!/bin/bash

# FermPlot Discovery Script
# Quick project exploration for Claude Code agents
# Usage: bash scripts/discover.sh [section]

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

print_header() {
    echo -e "\n${BLUE}=== $1 ===${NC}"
}

print_subheader() {
    echo -e "\n${CYAN}--- $1 ---${NC}"
}

print_success() {
    echo -e "${GREEN}✓${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}⚠${NC} $1"
}

print_error() {
    echo -e "${RED}✗${NC} $1"
}

# Check if command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Project Overview
discover_overview() {
    print_header "FermPlot Project Overview"
    
    echo "🧬 Bioprocess data analysis platform"
    echo "📊 Processes complex CSV files with multi-frequency time series"
    echo "⚡ Next.js frontend + FastAPI backend architecture"
    echo "🐳 Docker-based development and deployment"
    
    print_subheader "Git Information"
    if command_exists git; then
        echo "Branch: $(git branch --show-current 2>/dev/null || echo 'Not a git repo')"
        echo "Last commit: $(git log -1 --pretty=format:'%h - %s (%cr)' 2>/dev/null || echo 'No commits')"
        git status --porcelain 2>/dev/null | head -10
    else
        print_warning "Git not available"
    fi
}

# Project Structure
discover_structure() {
    print_header "Project Structure"
    
    if command_exists tree; then
        tree -L 3 -I 'node_modules|\.git|\.next|__pycache__|\.pytest_cache|venv|\.venv|uploads|data' -a
    else
        print_warning "Tree command not available, using ls -la"
        ls -la
        print_subheader "Key Directories"
        for dir in frontend backend docker docs .claude; do
            if [ -d "$dir" ]; then
                echo "📁 $dir/"
                ls -la "$dir" | head -5
                echo ""
            fi
        done
    fi
}

# Technology Stack
discover_tech_stack() {
    print_header "Technology Stack Discovery"
    
    print_subheader "Frontend (Next.js)"
    if [ -f "frontend/package.json" ]; then
        if command_exists jq; then
            print_success "Frontend package.json found"
            echo "Framework: $(jq -r '.dependencies.next // "Not found"' frontend/package.json)"
            echo "React: $(jq -r '.dependencies.react // "Not found"' frontend/package.json)"
            echo "TypeScript: $(jq -r '.devDependencies.typescript // "Not found"' frontend/package.json)"
            
            print_subheader "Available Scripts"
            jq -r '.scripts | to_entries[] | "  \(.key): \(.value)"' frontend/package.json
        else
            print_warning "jq not available, showing raw package.json info"
            head -20 frontend/package.json
        fi
    else
        print_error "frontend/package.json not found"
    fi
    
    print_subheader "Backend (FastAPI)"
    if [ -f "backend/pyproject.toml" ]; then
        print_success "Backend pyproject.toml found"
        echo "Python Dependencies (from pyproject.toml):"
        grep -A 20 '^\[project\]' backend/pyproject.toml | head -20
    else
        print_error "backend/pyproject.toml not found"
    fi
    
    print_subheader "Docker Setup"
    if [ -f "docker-compose.base.yml" ]; then
        print_success "Docker Compose configuration found"
        echo "Available compose files:"
        ls -1 docker-compose*.yml 2>/dev/null || echo "None found"
    else
        print_warning "Docker compose files not found"
    fi
}

# API Discovery
discover_api() {
    print_header "API Discovery"
    
    print_subheader "Available Endpoints"
    if [ -d "backend/app/api/endpoints" ]; then
        print_success "API endpoints directory found"
        
        # Find all router definitions. Uses a Python helper so multi-line
        # decorators like `@router.post(\n    "/path", ...)` still surface
        # their path (the previous grep+sed pipeline dropped those).
        # Limitations: only recognises `@router.<method>` for the five
        # standard verbs; `@router.api_route` / `@router.websocket` are
        # skipped. The path literal is captured by matching the first
        # string literal within 5 lines of the decorator — kwarg-first
        # decorators like `@router.get(response_model=X, path="/y")`
        # would be misread, but no such cases exist in the codebase.
        if command_exists python3; then
            echo "Discovered endpoints:"
            _endpoint_err=$(mktemp)
            if ! python3 - <<'PY' 2>"$_endpoint_err"
import pathlib
import re
import sys

ENDPOINTS_DIR = pathlib.Path("backend/app/api/endpoints")
DECORATOR = re.compile(r"@router\.(get|post|put|delete|patch)\b")
PATH_LITERAL = re.compile(r"""["']([^"']+)["']""")

rows = []
for path in sorted(ENDPOINTS_DIR.glob("*.py")):
    lines = path.read_text().splitlines()
    for idx, line in enumerate(lines):
        match = DECORATOR.search(line)
        if not match:
            continue
        method = match.group(1).upper()
        # Look at the decorator line and up to the next few lines for the first
        # string literal, which is the route path.
        route = None
        for probe in lines[idx : idx + 5]:
            path_match = PATH_LITERAL.search(probe)
            if path_match:
                route = path_match.group(1)
                break
        rows.append((method, route or "<unknown>", path.name))

if not rows:
    print("  (no endpoints matched)")
    sys.exit(0)

for method, route, source in rows:
    print(f"  {method:<6} {route}  ({source})")
PY
            then
                print_warning "Endpoint discovery failed; python3 stderr:"
                sed 's/^/    /' "$_endpoint_err" >&2
            fi
            rm -f "$_endpoint_err"
        else
            print_warning "python3 not found; skipping endpoint discovery"
            echo "Endpoint files:"
            ls -la backend/app/api/endpoints/
        fi
    else
        print_error "API endpoints directory not found"
    fi
    
    print_subheader "Database Models"
    if [ -d "backend/app/models" ]; then
        echo "Model files:"
        find backend/app/models -name "*.py" -exec basename {} .py \; 2>/dev/null || echo "None found"
    fi
    
    print_subheader "API Documentation"
    if [ -f "backend/docs/API.md" ]; then
        print_success "API documentation available at backend/docs/API.md"
    else
        print_warning "No API documentation found"
    fi
}

# Development Environment
discover_dev_environment() {
    print_header "Development Environment"
    
    print_subheader "Runtime Versions"
    if command_exists bun; then
        print_success "Bun: $(bun --version)"
    else
        print_warning "Bun not installed (recommended for frontend)"
    fi

    if command_exists node; then
        echo "Node.js: $(node --version)"
    else
        print_warning "Node.js not available"
    fi

    if command_exists uv; then
        print_success "UV: $(uv --version)"
    else
        print_warning "UV not installed (recommended for backend)"
    fi
    
    if command_exists python3; then
        print_success "Python: $(python3 --version)"
    elif command_exists python; then
        print_success "Python: $(python --version)"
    else
        print_warning "Python not available"
    fi
    
    if command_exists docker; then
        print_success "Docker: $(docker --version | head -1)"
        
        print_subheader "Running Containers"
        docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}" 2>/dev/null || print_warning "Cannot access Docker"
    else
        print_warning "Docker not available"
    fi
    
    print_subheader "Frontend Status"
    if [ -d "frontend/node_modules" ]; then
        print_success "Frontend dependencies installed"
    else
        print_warning "Frontend dependencies not installed (run: cd frontend && bun install)"
    fi
    
    if [ -d "frontend/.next" ]; then
        echo "Next.js build cache present"
    else
        echo "No Next.js build cache"
    fi
    
    print_subheader "Backend Status"
    if [ -d "backend/venv" ] || [ -d "backend/.venv" ]; then
        print_success "Python virtual environment found"
    else
        print_warning "No Python virtual environment found"
    fi
    
    if [ -d "backend/uploads" ]; then
        echo "Upload directory exists ($(ls backend/uploads 2>/dev/null | wc -l | tr -d ' ') files)"
    else
        echo "Upload directory not created yet"
    fi
}

# Sample Data
discover_sample_data() {
    print_header "Sample Data Discovery"
    
    print_subheader "Available Sample Files"
    if [ -d "backend/sample-data" ]; then
        echo "Sample data directory found:"
        ls -lh backend/sample-data/*.csv 2>/dev/null | awk '{print "  " $9 " (" $5 ")"}'
        
        echo ""
        echo "File count: $(ls backend/sample-data/*.csv 2>/dev/null | wc -l | tr -d ' ') CSV files"
        
        # Show first few lines of a sample file if available
        sample_file=$(ls backend/sample-data/*.csv 2>/dev/null | head -1)
        if [ -n "$sample_file" ]; then
            echo ""
            echo "Sample content from $(basename "$sample_file"):"
            head -3 "$sample_file" 2>/dev/null | cat -n || echo "Cannot read sample file"
        fi
    else
        print_error "Sample data directory not found"
    fi
}

# Documentation Structure
discover_docs() {
    print_header "Documentation Structure"
    
    print_subheader "Available Documentation"
    
    docs_found=()
    
    [ -f "README.md" ] && docs_found+=("📖 README.md - Main project overview")
    [ -f "CLAUDE.md" ] && docs_found+=("🤖 CLAUDE.md - Agent development guide")
    [ -f "AGENTS.md" ] && docs_found+=("👥 AGENTS.md - Agent operations")
    [ -f "frontend/README.md" ] && docs_found+=("⚛️  frontend/README.md - Frontend setup")
    [ -f "backend/README.md" ] && docs_found+=("🐍 backend/README.md - Backend setup")
    [ -f "backend/docs/API.md" ] && docs_found+=("🔌 backend/docs/API.md - API documentation")
    [ -f "backend/docs/DATABASE.md" ] && docs_found+=("🗄️  backend/docs/DATABASE.md - Database and migration policy")
    [ -f "docker/README.md" ] && docs_found+=("🐳 docker/README.md - Docker operations")
    [ -f "docs/api-inventory.md" ] && docs_found+=("🧭 docs/api-inventory.md - API surface inventory")
    [ -f "docs/verification-commands.md" ] && docs_found+=("✅ docs/verification-commands.md - Verification command matrix")
    [ -d "docs/contracts" ] && docs_found+=("📐 docs/contracts/ - Locked implementation contracts")
    
    if [ ${#docs_found[@]} -eq 0 ]; then
        print_warning "No documentation files found"
    else
        printf '%s\n' "${docs_found[@]}"
    fi
    
    print_subheader "Additional Documentation"
    if [ -d "docs" ]; then
        echo "docs/ directory contents:"
        find docs -maxdepth 2 -type f \( -name '*.md' -o -name '*.txt' \) | sort | sed 's#^#  #'
    else
        echo "No additional docs directory"
    fi
}

# Quick Health Check
health_check() {
    print_header "Quick Health Check"
    
    print_subheader "Services Status"
    
    # Check if development servers are running
    if command_exists curl; then
        # Frontend check
        if curl --max-time 5 -f http://localhost:3100 >/dev/null 2>&1; then
            print_success "Frontend running on port 3100"
        else
            echo "Frontend not running on port 3100"
        fi
        
        # Backend checks: Docker dev publishes 8100; local uvicorn commonly uses 8000.
        if curl --max-time 5 -f http://localhost:8100/health >/dev/null 2>&1; then
            print_success "Backend running on port 8100"
        elif curl --max-time 5 -f http://localhost:8000/health >/dev/null 2>&1; then
            print_success "Backend running on port 8000"
        else
            echo "Backend not running on port 8100 or 8000"
        fi
    else
        print_warning "curl not available - cannot check running services"
    fi
    
    # Check for common issues
    print_subheader "Common Issues Check"
    
    # Check for large node_modules
    if [ -d "frontend/node_modules" ]; then
        size=$(du -sh frontend/node_modules 2>/dev/null | cut -f1)
        echo "Frontend node_modules size: $size"
    fi
    
    # Check for Python cache
    pycache_count=$(find . -name "__pycache__" -type d 2>/dev/null | wc -l | tr -d ' ')
    if [ "$pycache_count" -gt 0 ]; then
        echo "Python cache directories found: $pycache_count (normal)"
    fi
}

# Show usage
show_usage() {
    echo "FermPlot Discovery Script"
    echo ""
    echo "Usage: bash scripts/discover.sh [section]"
    echo ""
    echo "Available sections:"
    echo "  overview     - Project overview and git status"
    echo "  structure    - Directory structure"
    echo "  tech         - Technology stack"
    echo "  api          - API endpoints discovery"
    echo "  dev          - Development environment"
    echo "  data         - Sample data files"
    echo "  docs         - Documentation structure"
    echo "  health       - Quick health check"
    echo "  all          - Run all sections (default)"
    echo ""
}

# Main execution
main() {
    local section=${1:-all}
    
    case $section in
        overview)
            discover_overview
            ;;
        structure)
            discover_structure
            ;;
        tech)
            discover_tech_stack
            ;;
        api)
            discover_api
            ;;
        dev)
            discover_dev_environment
            ;;
        data)
            discover_sample_data
            ;;
        docs)
            discover_docs
            ;;
        health)
            health_check
            ;;
        all)
            discover_overview
            discover_structure
            discover_tech_stack
            discover_api
            discover_dev_environment
            discover_sample_data
            discover_docs
            health_check
            ;;
        help|--help|-h)
            show_usage
            ;;
        *)
            echo "Unknown section: $section"
            show_usage
            exit 1
            ;;
    esac
    
    print_header "Discovery Complete"
    echo "💡 Use specific sections for focused exploration: bash scripts/discover.sh <section>"
    echo "📚 Check documentation files for detailed information"
}

# Run main function with all arguments
main "$@"
