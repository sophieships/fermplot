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

*   **Frontend Framework:** [Next.js](https://nextjs.org/) (React framework)
*   **Language:** [TypeScript](https://www.typescriptlang.org/)
*   **UI Components:** [shadcn/ui](https://ui.shadcn.com/)
*   **Charting Library:** [Plotly.js](https://plotly.com/javascript/)
*   **Data Grid Library:** [AG-Grid](https://www.ag-grid.com/) (Community Version)

## Getting Started

To get the development environment running:

1.  **Clone the repository:**
    ```bash
    git clone <repository-url>
    cd <repository-name>
    ```
2.  **Install dependencies:**
    ```bash
    npm install
    ```
3.  **Run the development server:**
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

## Future Development

*   User authentication and authorization
*   Database integration for data storage (e.g., PostgreSQL, MongoDB)
*   Advanced data visualization options (e.g., heatmaps, scatter plots, statistical charts)
*   Data processing and analysis modules (e.g., peak detection, growth rate calculation, statistical analysis)
*   File upload functionality for various data formats (CSV, Excel)
*   Reporting and data export features
*   Integration with lab equipment or LIMS (Laboratory Information Management Systems)

We welcome contributions and suggestions for future development! Please refer to the project's issue tracker for ongoing tasks and discussions.
