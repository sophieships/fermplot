# Bioprocess Data Analysis Platform

## Project Purpose

This project aims to develop a web-based application for bioprocess data analysis, targeting bioprocess scientists and engineers. The platform will enable users to upload, visualize, and analyze bioprocess data, facilitating process understanding, optimization, and troubleshooting.

## Target Users

*   Bioprocess Scientists
*   Biochemical Engineers
*   Researchers in biotechnology and biopharmaceutical development

## Current Features

*   **Sidebar Navigation:** Easy access to different sections of the application (Dashboard, Analytics, Data Management, Settings).
*   **Placeholder Pages:** Basic structure for upcoming features and functionalities.
*   **Dialogs:**
    *   Settings Dialog
    *   Help Dialog
    *   Search Dialog
*   **Basic Plotly Chart:** A simple Plotly chart is implemented on the Analytics page as a proof-of-concept for data visualization.
*   **Interactive Data Grid:** An AG-Grid component is implemented on the Reports page for displaying tabular bioprocess data.

## Tech Stack

*   **Backend:** [FastAPI](https://fastapi.tiangolo.com/) (Python) with pandas for data processing
*   **Database:** SQLite for MVP, PostgreSQL ready
*   **Frontend Framework:** [Next.js](https://nextjs.org/) (React framework)
*   **Language:** [TypeScript](https://www.typescriptlang.org/)
*   **UI Components:** [shadcn/ui](https://ui.shadcn.com/)
*   **Charting Library:** [ECharts](https://echarts.apache.org/) via echarts-for-react
*   **Data Grid Library:** [AG-Grid](https://www.ag-grid.com/) (Community Version)

## Getting Started

To get the development environment running:

1.  **Clone the repository:**
    ```bash
    git clone <repository-url>
    cd <repository-name>
    ```

### Frontend Setup
2.  **Install frontend dependencies:**
    ```bash
    cd frontend
    npm install
    ```
3.  **Run the frontend development server:**
    ```bash
    npm run dev
    ```
    Open [http://localhost:3000](http://localhost:3000) with your browser to see the application.

4. **If we encounter issues with the development server, we can try the following commands to remove dependencies, clear cache, and install dependencies again:**
    ```bash
    rm -rf node_modules .next package-lock.json
    npm cache clean --force
    npm install
    ```

### Backend Setup
5. **Setup Python environment:**
    ```bash
    cd backend
    python -m venv venv
    source venv/bin/activate  # or venv\Scripts\activate on Windows
    ```
6. **Install backend dependencies:**
    ```bash
    pip install -r requirements.txt
    ```
7. **Run the backend server:**
    ```bash
    uvicorn app.main:app --reload
    ```
    The API will be available at [http://localhost:8000](http://localhost:8000)

### Docker Setup
For the complete stack with one command:
```bash
docker-compose up
```
This will start both frontend (port 3000) and backend (port 8000) services.

## Performance Testing

This project includes automated performance testing tools to measure page load times and compare performance between different versions or branches.

### Quick Start - Branch Comparison

To compare your current feature branch with main:

```bash
# Ensure you're on your feature branch and have committed all changes
npm run perf:compare-branch
```

This will automatically:
1. Test your current branch performance
2. Switch to main and test it
3. Switch back to your branch
4. Generate a detailed comparison report

### Manual Performance Testing

#### Individual Performance Tests

Test the current version:
```bash
# Start the dev server first
npm run dev

# In another terminal, run the performance test
npm run perf:test "my-feature-branch"
```

#### Compare Two Test Results

After running performance tests for two different versions:
```bash
npm run perf:compare
```

### Performance Testing Workflow

#### For Feature Development:

1. **Before starting work on a feature:**
   ```bash
   git checkout main
   npm run perf:test main
   ```

2. **After implementing your feature:**
   ```bash
   git checkout your-feature-branch
   npm run perf:test your-feature-branch
   npm run perf:compare
   ```

3. **Or use the automated comparison:**
   ```bash
   npm run perf:compare-branch
   ```

#### Understanding Results

The performance tests measure:
- **Total Load Time**: Complete page load until network idle
- **DOM Content Loaded**: Time for DOM to be fully constructed
- **First Paint**: Time to first visual content
- **First Contentful Paint**: Time to first meaningful content

Results include:
- Page-by-page comparison
- Overall performance impact
- Regression/improvement analysis
- Detailed metrics in JSON format

#### Performance Test Output

Results are saved in `scripts/performance/results/` and include:
- Individual test results (JSON)
- Comparison reports (JSON)
- Summary analysis with recommendations

### Integration with Development Workflow

#### Pre-commit Hooks (Recommended)

Consider adding performance testing to your git workflow:

```bash
# Add to .git/hooks/pre-push (make executable)
#!/bin/bash
echo "Running performance comparison..."
npm run perf:compare-branch
```

#### CI/CD Integration

The performance testing tools can be integrated into your CI/CD pipeline to automatically detect performance regressions before merging to main.

### Performance Testing Best Practices

1. **Consistent Environment**: Always test in the same environment (local dev server)
2. **Multiple Runs**: Tests automatically run 3 times and average the results
3. **Clean State**: Ensure no other applications are consuming significant resources
4. **Commit Changes**: Always commit changes before running branch comparisons
5. **Review Results**: Analyze results to understand performance impacts before merging

### Troubleshooting Performance Tests

- **Server not starting**: Ensure port 3000 is available
- **Test failures**: Check that all dependencies are installed (`npm install`)
- **Inconsistent results**: Close other applications, check system resources
- **Missing results**: Ensure both test versions completed successfully

## Future Development

*   User authentication and authorization
*   Database integration for data storage (e.g., PostgreSQL, MongoDB)
*   Advanced data visualization options (e.g., heatmaps, scatter plots, statistical charts)
*   Data processing and analysis modules (e.g., peak detection, growth rate calculation, statistical analysis)
*   File upload functionality for various data formats (CSV, Excel)
*   Reporting and data export features
*   Integration with lab equipment or LIMS (Laboratory Information Management Systems)

We welcome contributions and suggestions for future development! Please refer to the project's issue tracker for ongoing tasks and discussions.
