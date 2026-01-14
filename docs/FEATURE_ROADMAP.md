# FermPlot Feature Roadmap

**Last Updated**: 2026-01-13
**Status**: Active Development

---

## Table of Contents

1. [Executive Summary](#executive-summary)
2. [Current State Analysis](#current-state-analysis)
3. [Priority Features](#priority-features)
   - [Multi-Run Comparison View](#1-multi-run-comparison-view)
   - [Rich Metric Library](#2-rich-metric-library)
4. [Future Features](#future-features)
5. [Technical Architecture](#technical-architecture)
6. [Implementation Timeline](#implementation-timeline)

---

## Executive Summary

### Vision
FermPlot is evolving from a single-run visualization tool to a comprehensive bioprocess analytics platform supporting both **R&D scientists** (process development, clone selection) and **Manufacturing/QA teams** (process monitoring, batch release, compliance).

### Key Metrics
- **Target Scale**: 20+ simultaneous run comparisons for campaign analysis
- **User Segments**: R&D + Manufacturing/QA equally weighted
- **Core Value Proposition**: Standardized data across bioreactor systems, powerful multi-run analytics

### Immediate Priorities
1. **Rich Metric Library** - Foundation for data standardization
2. **Multi-Run Comparison View** - Core analytical capability

---

## Current State Analysis

### What FermPlot Does Today

#### Data Pipeline
```
CSV Upload → Multi-frequency Parsing → PostgreSQL Storage → API Retrieval → Visualization
```

#### Backend Capabilities
| Feature | Status | Location |
|---------|--------|----------|
| CSV upload with validation | ✅ Complete | `backend/app/api/endpoints/upload.py` |
| Multi-frequency time-series parsing | ✅ Complete | `backend/app/core/csv_processor.py` |
| Unit extraction from headers | ✅ Complete | `backend/app/core/csv_processor.py` |
| Raw data retrieval | ✅ Complete | `backend/app/api/endpoints/data.py` |
| Interpolated data endpoint | ✅ Complete | `backend/app/api/endpoints/data.py` |
| Growth rate calculation | ✅ Complete | `backend/app/core/calculations.py` |
| Yield analysis | ✅ Complete | `backend/app/core/calculations.py` |
| Peak detection | ✅ Complete | `backend/app/core/calculations.py` |

#### Frontend Capabilities
| Feature | Status | Location |
|---------|--------|----------|
| Single-run visualization | ✅ Complete | `frontend/src/features/analytics/` |
| Runs table with AG-Grid | ✅ Complete | `frontend/src/features/runs/` |
| File upload interface | ✅ Complete | `frontend/src/features/upload/` |
| Dashboard with widgets | ✅ Complete | `frontend/src/components/dashboard/` |
| Dark/light theme | ✅ Complete | `frontend/src/components/theme-provider.tsx` |
| Keyboard shortcuts | ✅ Complete | `frontend/src/lib/keyboard-shortcuts/` |

#### Database Models
| Model | Purpose | Location |
|-------|---------|----------|
| `Unit` | Measurement unit definitions | `backend/app/models/domain.py` |
| `MeasurementType` | Standardized measurement types | `backend/app/models/domain.py` |
| `UploadedFile` | File upload tracking | `backend/app/models/domain.py` |
| `Measurement` | Time-series data storage | `backend/app/models/domain.py` |

### Feature Gaps to Address

| Feature | Current State | Target State | Priority |
|---------|---------------|--------------|----------|
| Multi-run comparison | Single run only | 20+ runs, grid + overlay | **HIGH** |
| Metric library with aliases | Basic types only | Sub-metrics, conversions, aliases | **HIGH** |
| Event annotations | None | Images, notes on timeline | Medium |
| Experiment grouping | Flat list | Full hierarchy | Medium |
| Data lineage | None | Visual tree | Medium |
| SPC control charts | None | UCL/LCL/AVG | Medium |
| Custom formulas | None | time_integral(), etc. | Low |
| Notebooks | None | Jupyter-style | Low |
| ML models | None | DOE, predictions | Low |
| Process flow diagrams | None | Downstream tracking | Low |

---

## Priority Features

### 1. Multi-Run Comparison View

#### Overview
Enable scientists to compare time-series data across 20+ bioprocess runs simultaneously, with synchronized interactions and flexible view modes.

#### User Stories
- As an R&D scientist, I want to compare pH profiles across 6 clone candidates to identify the best performer
- As a process engineer, I want to overlay 20+ batches on a single chart to identify outliers
- As a QA analyst, I want to see small multiples of all campaign batches to spot trends

#### Design Specifications

##### View Modes

**Mode 1: Small Multiples Grid**
```
┌─────────────┬─────────────┬─────────────┬─────────────┐
│   Run P001  │   Run P002  │   Run P003  │   Run P004  │
│  [chart]    │  [chart]    │  [chart]    │  [chart]    │
├─────────────┼─────────────┼─────────────┼─────────────┤
│   Run P005  │   Run P006  │   Run P007  │   Run P008  │
│  [chart]    │  [chart]    │  [chart]    │  [chart]    │
├─────────────┼─────────────┼─────────────┼─────────────┤
│   Run P009  │   Run P010  │   Run P011  │   Run P012  │
│  [chart]    │  [chart]    │  [chart]    │  [chart]    │
└─────────────┴─────────────┴─────────────┴─────────────┘
```
- Grid layout with 3-4 charts per row (responsive)
- Each mini-chart shows selected metric(s)
- Run ID and key stats displayed per cell
- Virtualized rendering for 20+ runs (react-window)

**Mode 2: Overlay Chart**
```
┌─────────────────────────────────────────────────────────┐
│  pH Over Time - 12 Runs                                 │
│  ───────────────────────────────────────────────────    │
│  8.0 ┤                                                  │
│      │    ╭──P001──╮                                    │
│  7.5 ┤   ╱  P002   ╲    ╭──────────────────────        │
│      │  ╱   P003    ╲  ╱                               │
│  7.0 ┤ ╱    ...      ╲╱                                │
│      │╱               ╲                                 │
│  6.5 ┼────────────────────────────────────────────────  │
│      0d    2d    4d    6d    8d    10d                  │
└─────────────────────────────────────────────────────────┘
│ Legend: ● P001  ● P002  ● P003  ● P004  ...            │
```
- Single chart with color-coded series
- Interactive legend for toggling runs
- Hover tooltip shows all run values at time point
- Best for pattern comparison and outlier detection

##### User Interface

**Route**: `/analytics/compare`

**Page Layout**:
```
┌────────────────────────────────────────────────────────────────┐
│ ← Back to Runs    Multi-Run Comparison    [Export ▼] [Share]  │
├────────────────────────────────────────────────────────────────┤
│ Metrics: [pH ✓] [DO ▼] [Temp ▼] [Titer ▼]    View: [Grid|Overlay]
├────────────────────────────────────────────────────────────────┤
│                                                                │
│                    [Chart Area - see modes above]              │
│                                                                │
├────────────────────────────────────────────────────────────────┤
│ Selected Runs (12)                              [Add column ▼] │
│ ┌──────┬──────────┬──────────┬─────────┬──────────┬──────────┐│
│ │ Run  │ Duration │ pH (Mean)│ DO (Min)│ Titer    │ Status   ││
│ ├──────┼──────────┼──────────┼─────────┼──────────┼──────────┤│
│ │ P001 │ 9d 13h   │ 7.312    │ 25.4    │ 15.659   │ Complete ││
│ │ P002 │ 9d 13h   │ 7.100    │ 24.1    │ 17.55    │ Complete ││
│ └──────┴──────────┴──────────┴─────────┴──────────┴──────────┘│
└────────────────────────────────────────────────────────────────┘
```

##### Interaction Behaviors

| Action | Behavior |
|--------|----------|
| Zoom on one chart | All charts zoom to same time range (synchronized) |
| Pan on one chart | All charts pan together |
| Hover on one chart | Highlight same time point on all charts |
| Click legend item | Toggle that run's visibility across all views |
| Double-click chart | Reset zoom to full time range |

##### Entry Points

1. **Runs Table** - Bulk select runs → Click "Compare Selected" toolbar button
2. **Analytics Page** - "Add to Comparison" button on single-run view
3. **Direct URL** - `/analytics/compare?runs=P001,P002,P003`

#### API Specifications

##### Bulk Data Endpoint
```
POST /api/data/bulk
Request Body:
{
  "file_ids": ["uuid1", "uuid2"],
  "metrics": ["ph", "do_percent"],       # optional (defaults to all)
  "interpolated": false,                 # optional
  "max_points_per_run": 1000             # optional
}

Limits:
- max 50 runs per request
- max 5000 points per run
- response capped at ~50MB (truncated=true if limited)

Response:
{
  "runs": [
    {
      "file_id": "uuid",
      "filename": "P001_data.csv",
      "variables": [
        {
          "variable_name": "ph",
          "variable_display_name": "pH",
          "unit": "pH",
          "times": [0, 0.5, 1.0, ...],
          "values": [6.8, 6.9, 7.0, ...]
        }
      ],
      "metadata": { ... }
    }
  ],
  "unified_metrics": ["ph", "do_percent", "temperature"],
  "time_range": { "min": 0, "max": 240 },
  "truncated": false
}
```

#### Technical Implementation

##### Frontend Components

```
frontend/src/features/comparison/
├── components/
│   ├── comparison-page.tsx          # Main page component
│   ├── comparison-toolbar.tsx       # Metric selection, view toggle
│   ├── small-multiples-grid.tsx     # Virtualized grid of mini-charts
│   ├── mini-chart.tsx               # Individual run chart
│   ├── overlay-chart.tsx            # Combined overlay view
│   ├── comparison-metadata.tsx      # Summary table below charts
│   └── run-selector-modal.tsx       # Add more runs to comparison
├── hooks/
│   ├── use-comparison-data.ts       # Fetch and cache bulk data
│   ├── use-synchronized-zoom.ts     # Coordinate zoom across charts
│   └── use-comparison-state.ts      # Selected runs, metrics, view mode
├── lib/
│   ├── chart-sync.ts                # ECharts connect/disconnect logic
│   └── color-palette.ts             # Distinct colors for 20+ runs
└── types/
    └── comparison.types.ts          # TypeScript interfaces
```

##### Backend Changes

```python
# backend/app/api/endpoints/data.py

@router.get("/bulk")
async def get_bulk_data(
    file_ids: str = Query(..., description="Comma-separated file UUIDs"),
    metrics: Optional[str] = Query(None, description="Filter to specific metrics"),
    interpolated: bool = Query(False),
    max_points: int = Query(1000, ge=100, le=5000),
    db: Session = Depends(get_db)
) -> BulkDataResponse:
    """Retrieve data for multiple files in a single request."""
    ids = [UUID(id.strip()) for id in file_ids.split(",")]
    # ... implementation
```

##### Performance Optimizations

| Technique | Purpose | Implementation |
|-----------|---------|----------------|
| Virtualization | Render only visible charts | `react-window` VariableSizeGrid |
| Lazy loading | Load data as panels scroll into view | Intersection Observer + fetch |
| Data caching | Avoid re-fetching on view toggle | React Query with stale-while-revalidate |
| Server aggregation | Reduce data transfer | `max_points` parameter with LTTB downsampling |
| ECharts connect | Coordinate zoom without prop drilling | `echarts.connect(groupId)` |

---

### 2. Rich Metric Library

#### Overview
A centralized system for defining, organizing, and standardizing bioprocess metrics across different bioreactor systems and data sources.

#### User Stories
- As a data engineer, I want to map "pH_PV_Primary" from one system and "pH_online" from another to the same canonical metric
- As a scientist, I want to see consistent metric names regardless of which bioreactor generated the data
- As a QA analyst, I want automatic unit conversions (g/L ↔ mg/L) when comparing across scales

#### Design Specifications

##### Metric Data Model

```
Metric (extends existing MeasurementType):
├── code: string (unique, e.g., "ph_online") [EXISTING]
├── name: string ("Online pH") [EXISTING - exposed as display_name in API]
├── description: string (optional) [EXISTING]
├── measurement_category: enum (process_variable, offline_assay, calculated, derived) [NEW]
│   └── Note: Distinct from data_type which controls storage format
├── default_unit_id: UUID reference [EXISTING]
├── data_type: enum (numeric, text, json, binary) [EXISTING - storage format]
├── molar_mass: float (for concentration conversions) [NEW]
├── is_timeseries: boolean [NEW]
│   └── When false, values stored in run_metrics table instead of measurements
├── valid_range_min/max: float (optional) [EXISTING]
├── alternative_names: string[] (for CSV column matching) [NEW]
│   └── ["pH_PV", "pH_PV_Primary", "pH_online", "Online pH Process Value"]
├── is_active: boolean [NEW - soft delete support]
├── is_reviewed: boolean [NEW - admin review flag for auto-created metrics]
├── metadata_schema: JSON Schema [EXISTING - do not re-add]
└── created_at, updated_at [EXISTING]

MetricHierarchy (NEW junction table for sub-metrics):
├── parent_metric_id: UUID FK → measurement_types.id
├── child_metric_id: UUID FK → measurement_types.id
├── priority: integer (ordering)
└── PRIMARY KEY (parent_metric_id, child_metric_id)

RunMetric (NEW table for scalar/non-timeseries metrics):
├── id: UUID
├── file_id: UUID FK → uploaded_files.id
├── measurement_type_id: UUID FK → measurement_types.id
├── value_numeric: float (nullable)
├── value_text: text (nullable)
├── value_json: JSONB (nullable)
├── metadata: JSONB (nullable)
└── created_at: timestamp
```

##### Metric Categories

| Category | Description | Examples |
|----------|-------------|----------|
| `process_variable` | Online sensors, continuous | pH, DO, Temperature, Agitation |
| `offline_assay` | Lab measurements, discrete | Titer, VCD, Glucose, Lactate |
| `calculated` | Derived from process variables | OUR, CER, RQ |
| `derived` | User-defined formulas | Specific productivity, Yield |

##### Field Distinction: data_type vs measurement_category

These two fields serve different purposes and should not be confused:

```
┌─────────────────────────────────────────────────────────────────────┐
│ data_type (storage format - EXISTING):                              │
│   • numeric - stored in value_numeric column                        │
│   • text - stored in value_text column                              │
│   • json - stored in value_json column                              │
│   • binary - stored in binary_data column                           │
│                                                                     │
│ measurement_category (scientific classification - NEW):             │
│   • process_variable - online sensors, continuous (pH, DO, Temp)    │
│   • offline_assay - lab measurements, discrete (Titer, VCD)         │
│   • calculated - derived from process variables (OUR, CER, RQ)      │
│   • derived - user-defined formulas (Specific productivity, Yield)  │
└─────────────────────────────────────────────────────────────────────┘
```

A metric can be `data_type=numeric` AND `measurement_category=offline_assay` (e.g., Titer is a number from a lab measurement).

##### User Interface

**Route**: `/data-library/metrics`

**Page Layout**:
```
┌────────────────────────────────────────────────────────────────┐
│ Data Library > Metrics                    [+ New Metric]       │
├────────────────────────────────────────────────────────────────┤
│ [Search metrics...]           Category: [All ▼]  Type: [All ▼] │
├──────────────────────────┬─────────────────────────────────────┤
│ Metrics (47)             │ Metric Details                      │
│ ┌──────────────────────┐ │ ┌─────────────────────────────────┐ │
│ │ ► Process Variables  │ │ │ Online pH                       │ │
│ │   ○ Online pH      ← │ │ │ Code: ph_online                 │ │
│ │   ○ Dissolved Oxygen │ │ │ Category: Process Variable      │ │
│ │   ○ Temperature      │ │ │ Default Unit: pH                │ │
│ │   ○ Agitation        │ │ │                                 │ │
│ │ ► Offline Assays     │ │ │ Alternative Names:              │ │
│ │   ○ Product Titer    │ │ │ • pH_PV                         │ │
│ │   ○ Viable Cell Dens │ │ │ • pH_PV_Primary                 │ │
│ │   ○ Glucose          │ │ │ • pH_online                     │ │
│ │ ► Calculated         │ │ │ • Online pH Process Value       │ │
│ │   ○ OUR              │ │ │ [+ Add alias]                   │ │
│ │   ○ CER              │ │ │                                 │ │
│ └──────────────────────┘ │ │ Sub-metrics (priority order):   │ │
│                          │ │ 1. pH_PV_Primary                │ │
│                          │ │ 2. pH_PV_Secondary              │ │
│                          │ │ 3. pH1                          │ │
│                          │ │ [Drag to reorder]               │ │
│                          │ │                                 │ │
│                          │ │ Used in 134 runs                │ │
│                          │ │ [View runs →]                   │ │
│                          │ └─────────────────────────────────┘ │
└──────────────────────────┴─────────────────────────────────────┘
```

##### Metric Resolution Algorithm

When processing CSV uploads, the system resolves column names to canonical metrics:

```python
def resolve_metric(column_name: str) -> ResolveResult:
    """
    Resolution priority:
    1. Exact match on code/name/alias
    2. Fuzzy match on aliases (>90% similarity)
    3. Return candidates when ambiguous, or empty list when unresolved
    """
    normalized = normalize_column_name(column_name)

    exact = exact_match(metrics_library, normalized)
    if exact:
        return ResolveResult(metric=exact, confidence=100.0, candidates=[(exact, 100.0)])

    candidates = fuzzy_matches(metrics_library, normalized, threshold=90)
    if not candidates:
        return ResolveResult(metric=None, confidence=0.0, candidates=[])

    candidates.sort(key=lambda c: c.score, reverse=True)
    if len(candidates) == 1:
        return ResolveResult(
            metric=candidates[0].metric,
            confidence=candidates[0].score,
            candidates=candidates
        )

    # Ambiguous: return candidates; caller may auto-pick candidates[0] but must flag
    return ResolveResult(metric=None, confidence=candidates[0].score, candidates=candidates)
```

#### API Specifications

##### Metrics CRUD

```
GET /api/metrics
  Query: measurement_category, search, limit, offset, include_inactive, include_unreviewed
  Response: { metrics: Metric[], total: number }

GET /api/metrics/{code}
  Response: Metric

POST /api/metrics
  Body: Metric (without code, auto-generated)
  Response: Metric

PUT /api/metrics/{code}
  Body: Partial<Metric>
  Response: Metric

DELETE /api/metrics/{code}
  Response: 204 No Content (soft delete sets is_active=false)

POST /api/metrics/{code}/review
  Response: Metric (marks is_reviewed=true)
```

##### Metric Resolution

```
POST /api/metrics/resolve
  Body: { column_names: string[] }
  Response: {
    resolved: { [column_name]: Metric },
    unresolved: string[],
    ambiguous: {
      [column_name]: {
        selected: Metric,
        candidates: Metric[]
      }
    }
  }
```

#### Database Schema

```sql
-- Extend existing measurement_types table
-- NOTE: metadata_schema already exists - do not re-add
ALTER TABLE measurement_types ADD COLUMN IF NOT EXISTS
    alternative_names JSONB DEFAULT '[]',
    molar_mass FLOAT,
    is_timeseries BOOLEAN DEFAULT true,
    measurement_category VARCHAR(50),
    is_active BOOLEAN DEFAULT true,
    is_reviewed BOOLEAN DEFAULT true;

-- Junction table for sub-metric relationships (replaces JSONB sub_metrics)
CREATE TABLE metric_hierarchies (
    parent_metric_id UUID REFERENCES measurement_types(id) ON DELETE CASCADE,
    child_metric_id UUID REFERENCES measurement_types(id) ON DELETE CASCADE,
    priority INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (parent_metric_id, child_metric_id)
);

-- Table for scalar (non-timeseries) metrics at run level
CREATE TABLE run_metrics (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    file_id UUID NOT NULL REFERENCES uploaded_files(id),
    measurement_type_id UUID NOT NULL REFERENCES measurement_types(id),
    value_numeric FLOAT,
    value_text TEXT,
    value_json JSONB,
    metadata JSONB,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- GIN index for efficient JSONB array searches (simpler than materialized view)
CREATE INDEX idx_mt_alternative_names ON measurement_types
  USING GIN (alternative_names jsonb_path_ops);

-- Partial index for active metrics only
CREATE INDEX idx_mt_active ON measurement_types (code)
  WHERE is_active = true;

-- Index for unreviewed metrics (admin workflow)
CREATE INDEX idx_mt_unreviewed ON measurement_types (created_at)
  WHERE is_reviewed = false;
```

#### Technical Implementation

##### Frontend Components

```
frontend/src/features/data-library/
├── components/
│   ├── metrics-page.tsx            # Main page
│   ├── metrics-list.tsx            # Left panel with categories
│   ├── metric-detail-panel.tsx     # Right panel with full details
│   ├── metric-form.tsx             # Create/edit form
│   ├── alternative-names-editor.tsx # Alias management
│   └── sub-metrics-editor.tsx      # Drag-to-reorder sub-metrics
├── hooks/
│   ├── use-metrics.ts              # Fetch metrics list
│   ├── use-metric-detail.ts        # Single metric details
│   └── use-metric-mutations.ts     # CRUD operations
└── types/
    └── metric.types.ts
```

##### Backend Services

```python
# backend/app/services/metric_resolver.py

class MetricResolver:
    """Service for resolving CSV column names to canonical metrics."""

    def __init__(self, db: Session):
        self.db = db
        self._cache = {}
        self._load_aliases()

    def _load_aliases(self):
        """Load all metric aliases into memory for fast lookup."""
        metrics = self.db.query(MeasurementType).all()
        for metric in metrics:
            self._cache[metric.code.lower()] = metric
            self._cache[metric.name.lower()] = metric
            for alias in metric.alternative_names or []:
                self._cache[alias.lower()] = metric

    def resolve(self, column_name: str) -> Optional[MeasurementType]:
        """Resolve a column name to a metric definition."""
        normalized = self._normalize(column_name)
        return self._cache.get(normalized)

    def resolve_batch(self, column_names: List[str]) -> Dict[str, Optional[MeasurementType]]:
        """Resolve multiple column names efficiently."""
        return {name: self.resolve(name) for name in column_names}
```

---

## Future Features

### Tier 2: Enhanced Analytics (Next Priority)

#### 3. Dynamic Column Addition
Add any metric column to runs table with aggregation options (Mean, Max, Min, Last, First).

**Implementation complexity**: Low (AG-Grid already supports dynamic columns)

#### 4. Event/Observation Annotations
Overlay images, notes, and event markers on time-series charts at specific timestamps.

**Key components**:
- Event model: `{ id, run_id, timestamp, type, title, description, image_url }`
- Chart markers: Vertical lines or icons at event times
- Event panel: Slide-out with full details and images

#### 5. Experiment-Level Grouping
Organize runs into experiments with summary views and statistics.

**Key components**:
- Experiment model: `{ id, name, description, runs[], created_at }`
- Experiment list page with summary cards
- Experiment detail view with aggregated charts

### Tier 3: Advanced Features

#### 6. SPC Control Charts
Statistical process control with UCL/LCL/AVG calculations.

**Chart types**:
- X-bar chart (process mean)
- R chart (process range)
- Moving range chart
- p-chart (proportion defective)

#### 7. Data Lineage Visualization
Visual tree showing seed train → production relationships.

**Key components**:
- Run relationships table: `{ parent_id, child_id, relationship_type }`
- Graph visualization (D3.js or similar)
- Lineage property inheritance

#### 8. Custom Formula Builder
Define calculated metrics with formulas like `time_integral(A)`.

**Formula types**:
- Arithmetic: `A + B`, `A * B`, `A / B`
- Aggregations: `mean(A)`, `max(A)`, `cumsum(A)`
- Time-based: `time_integral(A)`, `derivative(A)`, `lag(A, n)`

### Tier 4: Platform Capabilities

#### 9. Report Builder
Drag-and-drop report creation with charts, tables, and commentary.

#### 10. Jupyter-style Notebooks
Python code execution with data access from platform.

#### 11. ML Models
Pre-built templates for DOE, process characterization, outlier detection.

#### 12. Downstream Process Flow Diagrams
Visual unit operation flows with mass balance tracking.

---

## Technical Architecture

### System Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        Frontend (Next.js 15)                    │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐│
│  │ Analytics│  │   Runs   │  │  Library │  │    Comparison    ││
│  │  Feature │  │  Feature │  │  Feature │  │     Feature      ││
│  └────┬─────┘  └────┬─────┘  └────┬─────┘  └────────┬─────────┘│
│       │             │             │                  │          │
│  ┌────┴─────────────┴─────────────┴──────────────────┴────────┐ │
│  │                    API Client (lib/api/)                   │ │
│  └────────────────────────────────┬───────────────────────────┘ │
└───────────────────────────────────┼─────────────────────────────┘
                                    │ HTTP/REST
┌───────────────────────────────────┼─────────────────────────────┐
│                        Backend (FastAPI)                        │
│  ┌────────────────────────────────┴───────────────────────────┐ │
│  │                    API Router                              │ │
│  ├──────────┬──────────┬──────────┬──────────┬───────────────┤ │
│  │ /upload  │  /data   │ /metrics │ /analysis│ /experiments  │ │
│  └────┬─────┴────┬─────┴────┬─────┴────┬─────┴───────┬───────┘ │
│       │          │          │          │             │          │
│  ┌────┴──────────┴──────────┴──────────┴─────────────┴────────┐ │
│  │                    Services Layer                          │ │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────────────┐ │ │
│  │  │ CSV         │  │ Metric      │  │ Calculation         │ │ │
│  │  │ Processor   │  │ Resolver    │  │ Engine              │ │ │
│  │  └─────────────┘  └─────────────┘  └─────────────────────┘ │ │
│  └────────────────────────────────────────────────────────────┘ │
│                              │                                  │
│  ┌───────────────────────────┴────────────────────────────────┐ │
│  │                    SQLAlchemy ORM                          │ │
│  └────────────────────────────┬───────────────────────────────┘ │
└───────────────────────────────┼─────────────────────────────────┘
                                │
┌───────────────────────────────┼─────────────────────────────────┐
│                        PostgreSQL                               │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────────────┐│
│  │  units   │  │ measure- │  │ uploaded │  │   measurements   ││
│  │          │  │  ments   │  │  _files  │  │                  ││
│  └──────────┘  └──────────┘  └──────────┘  └──────────────────┘│
└─────────────────────────────────────────────────────────────────┘
```

### Key Technical Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Chart library | ECharts | Already in use, supports connect() for sync |
| Grid virtualization | react-window | Lightweight, proven for large lists |
| State management | @tanstack/react-query | Caching, background refresh, optimistic updates |
| Drag-and-drop | dnd-kit | Already in use for dashboard widgets |
| Fuzzy matching | rapidfuzz | Fast string similarity, pure Python, better maintained than python-Levenshtein |
| Sub-metric storage | Junction table | Referential integrity over JSONB arrays |
| Scalar metrics | run_metrics table | Separate storage for non-timeseries data |
| Metric deletion | Soft delete | Preserve FK integrity, allow recovery |
| Unknown metrics | Auto-create + review flag | Balance usability with data quality (see Design Decisions) |

---

## Work Chunks

Work is organized into self-contained chunks suitable for Claude Code agent sessions. Each chunk has clear scope, files to modify, and verification steps.

---

### Feature 1: Rich Metric Library

#### Chunk 1.1: Database Schema Extension
**Scope**: Extend MeasurementType model with new fields for metric library

**Files to modify**:
- `backend/app/models/domain.py`

**Detailed tasks**:
- Add `alternative_names: Mapped[Optional[list]] = mapped_column(JSONB, default=list)` - array of strings for CSV column matching
- Add `molar_mass: Mapped[Optional[float]] = mapped_column(Float)` - for concentration unit conversions
- Add `is_timeseries: Mapped[bool] = mapped_column(Boolean, default=True)` - distinguish time-series from scalar metrics
- Add `measurement_category: Mapped[Optional[str]] = mapped_column(String(50))` - scientific classification (NOT storage format, see Field Distinction above)
- Add `is_active: Mapped[bool] = mapped_column(Boolean, default=True)` - soft delete support
- Add `is_reviewed: Mapped[bool] = mapped_column(Boolean, default=True)` - admin review flag for auto-created metrics
- **DO NOT add `metadata_schema`** - already exists at line 158 of domain.py
- **DO NOT add `sub_metrics` as JSONB** - use MetricHierarchy junction table instead (see below)

**New Model - MetricHierarchy** (add to domain.py):
```python
class MetricHierarchy(Base):
    """Parent-child relationships between metrics with priority ordering."""
    __tablename__ = "metric_hierarchies"

    parent_metric_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        primary_key=True
    )
    child_metric_id = Column(
        UUID(as_uuid=True),
        ForeignKey("measurement_types.id", ondelete="CASCADE"),
        primary_key=True
    )
    priority = Column(Integer, nullable=False, default=0)
```

**New Model - RunMetric** (add to domain.py):
```python
class RunMetric(Base):
    """Scalar (non-timeseries) metrics at the run level."""
    __tablename__ = "run_metrics"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    file_id = Column(UUID(as_uuid=True), ForeignKey("uploaded_files.id"), nullable=False)
    measurement_type_id = Column(UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False)
    value_numeric = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    value_json = Column(JSONB, nullable=True)
    metadata = Column(JSONB, nullable=True)
    created_at = Column("created_at", nullable=False, server_default=text('CURRENT_TIMESTAMP'))
```

**Verification**:
```bash
cd backend && python -c "from app.models.domain import MeasurementType, MetricHierarchy, RunMetric; print('OK')"
```

---

#### Chunk 1.2: Database Migration
**Scope**: Create and apply Alembic migration for schema changes

**Files to create**:
- `backend/alembic/versions/xxxx_add_metric_library_fields.py`

**Detailed tasks**:
- Run `cd backend && alembic revision --autogenerate -m "add_metric_library_fields"`
- Review generated migration - ensure it adds all new columns
- Add downgrade logic to remove columns
- Test migration: `alembic upgrade head`
- Test rollback: `alembic downgrade -1`
- Re-apply: `alembic upgrade head`

**Verification**:
```bash
cd backend && alembic upgrade head && alembic downgrade -1 && alembic upgrade head
```

---

#### Chunk 1.3: Pydantic Schemas for Metrics API
**Scope**: Create request/response schemas for metrics endpoints with proper field mapping

**Files to create**:
- `backend/app/schemas/metrics.py`

**Detailed tasks**:
- Create `MetricBase` schema with field aliases mapping DB → API names
- Create `MetricCreate` schema (without id/code)
- Create `MetricUpdate` schema (all fields optional)
- Create `MetricResponse` schema (includes id, code, timestamps, sub_metrics from junction table)
- Create `SubMetricResponse` for hierarchy data
- Create `MetricListResponse` schema with pagination
- Create `MetricResolveRequest` schema (list of column names)
- Create `MetricResolveResponse` schema (resolved + unresolved + **ambiguous**)

**Schema structure with field mapping**:
```python
from pydantic import BaseModel, Field
from typing import Optional, Literal
from uuid import UUID
from datetime import datetime

class MetricBase(BaseModel):
    # Map DB 'name' to API 'display_name' for clarity
    display_name: str = Field(..., alias="name")
    description: Optional[str] = None
    measurement_category: Optional[Literal[
        "process_variable", "offline_assay", "calculated", "derived"
    ]] = None
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[float] = None
    is_timeseries: bool = True
    alternative_names: list[str] = Field(default_factory=list)
    # Map DB field names to API field names
    validation_min: Optional[float] = Field(None, alias="valid_range_min")
    validation_max: Optional[float] = Field(None, alias="valid_range_max")

    class Config:
        populate_by_name = True  # Allow both alias and field name


class MetricCreate(MetricBase):
    """Create metric - code auto-generated from display_name."""
    pass


class MetricUpdate(BaseModel):
    """Update metric - all fields optional."""
    display_name: Optional[str] = Field(None, alias="name")
    description: Optional[str] = None
    measurement_category: Optional[str] = None
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[float] = None
    is_timeseries: Optional[bool] = None
    alternative_names: Optional[list[str]] = None
    validation_min: Optional[float] = Field(None, alias="valid_range_min")
    validation_max: Optional[float] = Field(None, alias="valid_range_max")

    class Config:
        populate_by_name = True


class SubMetricResponse(BaseModel):
    """Child metric in hierarchy."""
    code: str
    display_name: str = Field(..., alias="name")
    priority: int

    class Config:
        populate_by_name = True


class MetricResponse(MetricBase):
    """Full metric response with sub-metrics from junction table."""
    id: UUID
    code: str
    sub_metrics: list[SubMetricResponse] = Field(default_factory=list)
    is_active: bool = True
    is_reviewed: bool = True
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
        populate_by_name = True


class MetricResolveRequest(BaseModel):
    column_names: list[str]


class AmbiguousResolution(BaseModel):
    """Ambiguous match with selected best candidate and alternatives."""
    selected: MetricResponse
    candidates: list[MetricResponse]


class MetricResolveResponse(BaseModel):
    resolved: dict[str, MetricResponse]
    unresolved: list[str]
    ambiguous: dict[str, AmbiguousResolution]  # Columns with multiple matches
```

**Verification**:
```bash
cd backend && python -c "from app.schemas.metrics import MetricCreate, MetricResponse, MetricResolveResponse; print('OK')"
```

---

#### Chunk 1.4: Metrics CRUD API Endpoints
**Scope**: Implement REST endpoints for metric management with soft delete

**Files to create**:
- `backend/app/api/endpoints/metrics.py`

**Files to modify**:
- `backend/app/main.py` (add metrics router - NOT router.py which doesn't exist)

**main.py modification**:
```python
from app.api.endpoints import upload, data, analysis, docs, metrics
# ...
app.include_router(metrics.router, prefix="/api", tags=["metrics"])
```

**Detailed tasks**:
- Implement `GET /api/metrics` - list **active** metrics with filtering by measurement_category, search term
- Implement `GET /api/metrics/{code}` - get single metric by code
- Implement `POST /api/metrics` - create new metric (auto-generate code from display_name)
- Implement `PUT /api/metrics/{code}` - update existing metric
- Implement `DELETE /api/metrics/{code}` - **soft delete** (set is_active=False, preserves FK integrity)

**Endpoint details**:
```python
@router.get("/metrics", response_model=MetricListResponse)
async def list_metrics(
    category: Optional[str] = Query(None, alias="measurement_category"),
    search: Optional[str] = Query(None),
    include_inactive: bool = Query(False),  # Opt-in to see soft-deleted
    include_unreviewed: bool = Query(False),  # Opt-in to see auto-created pending review
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """List metrics with optional filtering. Excludes soft-deleted and unreviewed by default."""
    query = db.query(MeasurementType)
    if not include_inactive:
        query = query.filter(MeasurementType.is_active == True)
    if not include_unreviewed:
        query = query.filter(MeasurementType.is_reviewed == True)
    # ... rest of filtering

@router.get("/metrics/{code}", response_model=MetricResponse)
async def get_metric(code: str, db: Session = Depends(get_db)):
    """Get a single metric by code."""

@router.post("/metrics", response_model=MetricResponse, status_code=201)
async def create_metric(metric: MetricCreate, db: Session = Depends(get_db)):
    """Create a new metric definition. Code auto-generated from display_name."""

@router.put("/metrics/{code}", response_model=MetricResponse)
async def update_metric(code: str, metric: MetricUpdate, db: Session = Depends(get_db)):
    """Update an existing metric."""

@router.delete("/metrics/{code}", status_code=204)
async def delete_metric(code: str, db: Session = Depends(get_db)):
    """Soft delete a metric (set is_active=False). Preserves FK references."""
    metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if not metric:
        raise HTTPException(404, "Metric not found")
    metric.is_active = False
    db.commit()
    return Response(status_code=204)

@router.post("/metrics/{code}/review", response_model=MetricResponse)
async def review_metric(code: str, db: Session = Depends(get_db)):
    """Mark an auto-created metric as reviewed (admin action)."""
    metric = db.query(MeasurementType).filter(MeasurementType.code == code).first()
    if not metric:
        raise HTTPException(404, "Metric not found")
    metric.is_reviewed = True
    db.commit()
    return metric
```

**Verification**:
```bash
cd backend && pytest tests/api/test_metrics.py -v
```

---

#### Chunk 1.5: Metric Resolver Service
**Scope**: Create service for resolving CSV column names to canonical metrics with disambiguation

**Files to create**:
- `backend/app/services/__init__.py` (if not exists)
- `backend/app/services/metric_resolver.py`

**Dependencies to add** (backend/requirements.base.txt):
```
rapidfuzz>=3.0.0
```

**Detailed tasks**:
- Create `ResolveResult` dataclass to hold metric, confidence, and all candidates
- Create `MetricResolver` class with constructor taking db session
- Implement `_load()` to cache only **active** metrics
- Implement `_normalize(column_name)` to standardize input (lowercase, strip, remove units)
- Implement `resolve(column_name)` returning ResolveResult with disambiguation support
- Implement `resolve_batch(column_names)` for multiple columns
- **Critical**: When multiple metrics match above threshold, return ALL candidates instead of arbitrary pick

**Full implementation with disambiguation**:
```python
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass
from sqlalchemy.orm import Session
from rapidfuzz import fuzz
from app.models.domain import MeasurementType


@dataclass
class ResolveResult:
    """Result of metric resolution."""
    metric: Optional[MeasurementType]  # None if unresolved OR ambiguous
    confidence: float
    candidates: List[Tuple[MeasurementType, float]]  # All matches above threshold


class MetricResolver:
    """Resolve CSV column names to canonical metric definitions."""

    FUZZY_THRESHOLD = 90  # Minimum similarity score

    def __init__(self, db: Session):
        self.db = db
        self._exact_cache: Dict[str, MeasurementType] = {}
        self._metrics: List[MeasurementType] = []
        self._load()

    def _load(self):
        """Load all active metrics and build lookup caches."""
        self._metrics = self.db.query(MeasurementType).filter(
            MeasurementType.is_active == True
        ).all()
        for metric in self._metrics:
            self._exact_cache[metric.code.lower()] = metric
            self._exact_cache[metric.name.lower()] = metric
            for alias in metric.alternative_names or []:
                self._exact_cache[alias.lower()] = metric

    def _normalize(self, column_name: str) -> str:
        """Normalize column name for matching."""
        import re
        # Remove unit suffix in parentheses: "Temperature (°C)" → "Temperature"
        name = re.sub(r'\s*\([^)]*\)\s*$', '', column_name)
        return name.strip().lower()

    def resolve(self, column_name: str) -> ResolveResult:
        """
        Resolve a column name to a metric definition.

        Returns ResolveResult with:
        - metric: The matched metric (None if unresolved OR ambiguous)
        - confidence: Match confidence (100 for exact, fuzzy score otherwise)
        - candidates: All metrics matching above threshold (for disambiguation UI)
        """
        normalized = self._normalize(column_name)

        # Try exact match first
        if normalized in self._exact_cache:
            return ResolveResult(
                metric=self._exact_cache[normalized],
                confidence=100.0,
                candidates=[(self._exact_cache[normalized], 100.0)]
            )

        # Fuzzy matching - collect ALL candidates above threshold
        candidates: List[Tuple[MeasurementType, float]] = []

        for metric in self._metrics:
            best_score = 0.0
            for alias in [metric.code, metric.name] + (metric.alternative_names or []):
                score = fuzz.ratio(normalized, alias.lower())
                best_score = max(best_score, score)

            if best_score >= self.FUZZY_THRESHOLD:
                candidates.append((metric, best_score))

        # Sort by score descending
        candidates.sort(key=lambda x: x[1], reverse=True)

        if len(candidates) == 0:
            # No matches - unresolved
            return ResolveResult(metric=None, confidence=0.0, candidates=[])
        elif len(candidates) == 1:
            # Single unambiguous match
            return ResolveResult(
                metric=candidates[0][0],
                confidence=candidates[0][1],
                candidates=candidates
            )
        else:
            # AMBIGUOUS: Multiple matches above threshold
            # Return None for metric - caller must handle disambiguation
            return ResolveResult(
                metric=None,
                confidence=candidates[0][1],
                candidates=candidates
            )

    def resolve_batch(self, column_names: List[str]) -> Dict[str, ResolveResult]:
        """Resolve multiple column names."""
        return {name: self.resolve(name) for name in column_names}
```

**Verification**:
```bash
cd backend && pytest tests/services/test_metric_resolver.py -v
```

---

#### Chunk 1.6: Metric Resolution API Endpoint
**Scope**: Add endpoint for resolving column names to metrics with ambiguity handling

**Files to modify**:
- `backend/app/api/endpoints/metrics.py`

**Detailed tasks**:
- Add `POST /api/metrics/resolve` endpoint
- Accept list of column names in request body
- Return object with:
  - `resolved`: columns with single unambiguous match
  - `unresolved`: columns with no matches
  - `ambiguous`: columns with multiple matches (includes selected + candidates)

**Endpoint implementation**:
```python
@router.post("/metrics/resolve", response_model=MetricResolveResponse)
async def resolve_metrics(
    request: MetricResolveRequest,
    db: Session = Depends(get_db)
):
    """
    Resolve column names to metrics.

    Returns:
    - resolved: Columns with single unambiguous match
    - unresolved: Columns with no matches
    - ambiguous: Columns with multiple matches (selected + candidates)
    """
    resolver = MetricResolver(db)
    results = resolver.resolve_batch(request.column_names)

    resolved = {}
    unresolved = []
    ambiguous = {}

    for column, result in results.items():
        if result.metric is not None:
            resolved[column] = result.metric
        elif len(result.candidates) > 1:
            # Multiple matches - return candidates and recommended match
            ambiguous[column] = {
                "selected": result.candidates[0][0],
                "candidates": [c[0] for c in result.candidates]
            }
        else:
            unresolved.append(column)

    return MetricResolveResponse(
        resolved=resolved,
        unresolved=unresolved,
        ambiguous=ambiguous
    )
```

**Verification**:
```bash
# Test with ambiguous input (e.g., "Temp" might match Temperature and Temp_Probe)
curl -X POST http://localhost:8000/api/metrics/resolve \
  -H "Content-Type: application/json" \
  -d '{"column_names": ["pH", "DO (%)", "Temp", "Unknown Column"]}'

# Expected response includes ambiguous field:
# {
#   "resolved": {"pH": {...}, "DO (%)": {...}},
#   "unresolved": ["Unknown Column"],
#   "ambiguous": {
#     "Temp": {
#       "selected": {...temperature...},
#       "candidates": [{...temperature...}, {...temp_probe...}]
#     }
#   }
# }
```

---

#### Chunk 1.7: Seed Database with Common Metrics
**Scope**: Create seed data for standard bioprocess metrics with CLI command

**Files to create**:
- `backend/app/db/seeds/__init__.py`
- `backend/app/db/seeds/metrics.py`
- `backend/app/db/seeds/runner.py` (CLI entry point)

**Detailed tasks**:
- Define process variables: pH, DO, Temperature, Agitation, Pressure, Air Flow, O2 Flow
- Define offline assays: Product Titer, VCD, Viability, Glucose, Lactate, Ammonia, Osmolality
- Define calculated metrics: OUR, CER, RQ, kLa
- Include alternative_names for each (common variations from different bioreactor vendors)
- Create `seed_metrics(db: Session, dry_run: bool)` function with idempotent INSERT ... ON CONFLICT logic
- Create CLI runner with `--dry-run` option
- Mark seeded metrics as `is_reviewed=True` (pre-approved)

**Seed data example**:
```python
COMMON_METRICS = [
    {
        "code": "ph_online",
        "name": "Online pH",
        "measurement_category": "process_variable",
        "is_timeseries": True,
        "is_reviewed": True,  # Pre-approved standard metric
        "alternative_names": ["pH", "pH_PV", "pH_PV_Primary", "pH_online", "Online pH Process Value"]
    },
    {
        "code": "do_percent",
        "name": "Dissolved Oxygen",
        "measurement_category": "process_variable",
        "is_timeseries": True,
        "is_reviewed": True,
        "alternative_names": ["DO", "DO (%)", "Dissolved oxygen (%)", "DO_PV", "pO2"]
    },
    # ... more metrics
]
```

**CLI runner** (runner.py):
```python
"""CLI for seeding database with initial data."""
import click
from sqlalchemy.orm import Session
from app.db.database import get_db
from app.db.seeds.metrics import seed_metrics


@click.group()
def cli():
    """Database seeding commands."""
    pass


@cli.command()
@click.option('--dry-run', is_flag=True, help='Show what would be seeded without committing')
def metrics(dry_run: bool):
    """Seed standard bioprocess metrics."""
    db = next(get_db())
    try:
        result = seed_metrics(db, dry_run=dry_run)
        click.echo(f"Created: {result['created']}, Updated: {result['updated']}, Skipped: {result['skipped']}")
        if not dry_run:
            db.commit()
            click.echo("Committed successfully.")
    finally:
        db.close()


if __name__ == '__main__':
    cli()
```

**Verification**:
```bash
cd backend && python -m app.db.seeds.runner metrics --dry-run
cd backend && python -m app.db.seeds.runner metrics
```

---

#### Chunk 1.8: Integrate Resolver into CSV Processor
**Scope**: Use MetricResolver during CSV upload to normalize column names and handle unknowns gracefully

**Files to modify**:
- `backend/app/core/csv_processor.py`
- `backend/app/api/endpoints/upload.py`

**Detailed tasks**:
- Import MetricResolver in csv_processor.py
- After parsing column headers, resolve each to canonical metric using ResolveResult
- For **resolved** columns: use `metric.code` as `variable_name`, link `measurement_type_id`
- For **ambiguous** columns: use highest-confidence match but flag in response (selected + candidates)
- For **unresolved** columns: **auto-create** new MeasurementType with `is_reviewed=False` (see Design Decisions)
- **Do NOT skip unresolved columns** - all data is preserved
- Update upload response to include detailed `resolution_status`

**Updated upload response schema**:
```python
class UploadResponse(BaseModel):
    file_id: UUID
    filename: str
    variables: List[str]
    time_range: Dict[str, Any]
    resolution_status: Dict[str, Any] = Field(default_factory=lambda: {
        "resolved": [],       # Columns matched to existing metrics
        "auto_created": [],   # Columns that created new metric types (pending review)
        "ambiguous": {}       # {col: {"selected": code, "candidates": [code, ...]}}
    })
```

**CSV Processor integration**:
```python
def _resolve_variable(self, column_name: str, resolver: MetricResolver, db: Session) -> Tuple[str, str, Optional[List[str]]]:
    """
    Resolve column to metric.

    Returns: (variable_name, status, candidates)
    - status: 'resolved', 'auto_created', or 'ambiguous'
    - candidates: list of candidate codes (ordered by confidence) if ambiguous, else None
    """
    result = resolver.resolve(column_name)

    if result.metric is not None:
        # Single unambiguous match
        return (result.metric.code, 'resolved', None)
    elif len(result.candidates) > 1:
        # Ambiguous - use highest-confidence match but flag it
        best_match = result.candidates[0][0]
        return (
            best_match.code,
            'ambiguous',
            [c[0].code for c in result.candidates]
        )
    else:
        # No match - auto-create new metric type
        new_code = self._standardize_name(column_name)
        new_metric = MeasurementType(
            code=new_code,
            name=column_name,
            is_timeseries=True,
            is_reviewed=False,  # Flag for admin review
            is_active=True
        )
        db.add(new_metric)
        db.flush()  # Get ID
        return (new_code, 'auto_created', None)
```

When building `resolution_status.ambiguous`, set `selected` to the chosen `variable_name` and `candidates` to the ordered list returned above.

**Frontend UI requirement** (Critical):
The upload feature MUST prominently display `resolution_status.ambiguous` to users. Without this, ambiguous mappings become silent data quality issues.

Required UI behavior:
- If `resolution_status.ambiguous` is non-empty, show a warning banner/toast after upload
- Banner should list affected columns and their candidate metrics
- Provide action to view details or navigate to Data Library to resolve
- Do NOT hide this in a collapsed section or require user to expand to see it

Example warning:
```
⚠️ 2 columns were mapped with uncertainty:
  • "Temp" → matched to "Temperature (°C)" (also matched: "Temp Probe", "Temperature (K)")
  • "OD" → matched to "Optical Density" (also matched: "OD600", "OD_offline")

  [View Details] [Dismiss]
```

**Verification**:
- Upload CSV with known metric names → verify `resolution_status.resolved` populated
- Upload CSV with unknown column → verify new metric created with `is_reviewed=False`
- Upload CSV with ambiguous column (e.g., "Temp") → verify `resolution_status.ambiguous` populated
- **Verify warning banner appears for ambiguous columns** - this is critical for data quality

---

#### Chunk 1.9: Frontend API Client for Metrics
**Scope**: Add metrics endpoints to frontend API client

**Files to create**:
- `frontend/src/lib/api/endpoints/metrics.ts`

**Files to modify**:
- `frontend/src/lib/api/client.ts`

**Detailed tasks**:
- Define TypeScript types matching backend schemas (note field mappings)
- Implement `getMetrics(params)`, `getMetric(code)`, `createMetric(data)`, `updateMetric(code, data)`, `deleteMetric(code)`
- Add Zod schemas for response validation

**Types** (updated to match backend):
```typescript
export interface SubMetric {
  code: string;
  display_name: string;
  priority: number;
}

export interface Metric {
  id: string;
  code: string;
  display_name: string;  // Maps from backend 'name'
  description?: string;
  measurement_category?: 'process_variable' | 'offline_assay' | 'calculated' | 'derived';
  default_unit_id?: string;
  molar_mass?: number;
  is_timeseries: boolean;
  alternative_names: string[];
  sub_metrics: SubMetric[];
  is_active: boolean;
  is_reviewed: boolean;
  validation_min?: number;  // Maps from backend 'valid_range_min'
  validation_max?: number;  // Maps from backend 'valid_range_max'
  created_at: string;
  updated_at: string;
}

export interface MetricResolveResponse {
  resolved: Record<string, Metric>;
  unresolved: string[];
  ambiguous: Record<string, {
    selected: Metric;
    candidates: Metric[];
  }>;
}
```

**Verification**:
```bash
cd frontend && bun run test -- --grep "metrics"
```

---

#### Chunk 1.9b: Add Required Dependencies
**Scope**: Add missing npm and pip packages required by new features

**Files to modify**:
- `backend/requirements.base.txt`
- `frontend/package.json`

**Backend dependencies** (add to requirements.base.txt):
```
rapidfuzz>=3.0.0
click>=8.0.0
```

**Frontend dependencies** (add to package.json):
```json
{
  "dependencies": {
    "@tanstack/react-query": "^5.0.0",
    "react-window": "^1.8.10"
  },
  "devDependencies": {
    "@types/react-window": "^1.8.8"
  }
}
```

**Verification**:
```bash
cd backend && pip install -r requirements.base.txt && python -c "import rapidfuzz; import click; print('OK')"
cd frontend && bun install && bun run build
```

---

#### Chunk 1.10: Frontend Metrics List Page
**Scope**: Create main metrics library page with list and search

**Files to create**:
- `frontend/src/app/(dashboard)/data-library/metrics/page.tsx`
- `frontend/src/features/data-library/components/metrics-page.tsx`
- `frontend/src/features/data-library/components/metrics-list.tsx`
- `frontend/src/features/data-library/hooks/use-metrics.ts`

**Detailed tasks**:
- Create page route at /data-library/metrics
- Create useMetrics hook with React Query
- Build left panel with collapsible category groups
- Add search input with debounced filtering
- Handle loading and error states

**Verification**:
- Navigate to /data-library/metrics
- See list of seeded metrics grouped by category
- Search filters list correctly

---

#### Chunk 1.11: Frontend Metric Detail Panel
**Scope**: Create detail view for selected metric

**Files to create**:
- `frontend/src/features/data-library/components/metric-detail-panel.tsx`
- `frontend/src/features/data-library/hooks/use-metric-detail.ts`

**Detailed tasks**:
- Display all metric properties in organized sections
- Show alternative names as chips/tags
- Show sub-metrics in priority order
- Add Edit and Delete buttons

**Verification**:
- Select metric in list
- Detail panel shows correct data

---

#### Chunk 1.12: Frontend Metric Form (Create/Edit)
**Scope**: Form for creating and editing metrics

**Files to create**:
- `frontend/src/features/data-library/components/metric-form.tsx`
- `frontend/src/features/data-library/components/alternative-names-editor.tsx`
- `frontend/src/features/data-library/components/sub-metrics-editor.tsx`
- `frontend/src/features/data-library/hooks/use-metric-mutations.ts`

**Detailed tasks**:
- Create modal form with all metric fields
- Create alternative-names-editor: chip input with add/remove
- Create sub-metrics-editor: drag-to-reorder list using dnd-kit
- Form validation with Zod schema
- Handle create and update mutations

**Verification**:
- Click "New Metric", fill form, submit
- Verify metric appears in list
- Edit existing metric, verify changes persist

---

### Feature 2: Multi-Run Comparison

#### Chunk 2.1: Bulk Data API Endpoint
**Scope**: Create endpoint for fetching data from multiple runs at once with safety limits

**Files to modify**:
- `backend/app/api/endpoints/data.py`

**Files to create**:
- `backend/app/schemas/bulk_data.py`

**Detailed tasks**:
- Create BulkDataRequest and BulkDataResponse schemas
- Implement `POST /api/data/bulk` endpoint (POST avoids URL length limits)
- Accept file_ids as JSON array in request body
- Add `MAX_RUNS = 50` limit to prevent OOM
- Return unified response with all runs, flag if data was truncated

**Schema definitions**:
```python
from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
from uuid import UUID

class BulkDataRequest(BaseModel):
    """Request for bulk data retrieval."""
    file_ids: List[UUID] = Field(..., max_length=50, description="Max 50 runs per request")
    metrics: Optional[List[str]] = None
    interpolated: bool = False
    max_points_per_run: int = Field(1000, ge=100, le=5000)


class RunData(BaseModel):
    """Data for a single run."""
    file_id: UUID
    filename: str
    variables: List[Dict[str, Any]]
    metadata: Dict[str, Any]


class BulkDataResponse(BaseModel):
    """Response containing data for multiple runs."""
    runs: List[RunData]
    unified_metrics: List[str]
    time_range: Dict[str, float]
    truncated: bool = False  # True if data was limited
```

**Endpoint signature**:
```python
MAX_RUNS = 50

@router.post("/data/bulk", response_model=BulkDataResponse)
async def get_bulk_data(
    request: BulkDataRequest,
    db: Session = Depends(get_db)
) -> BulkDataResponse:
    """
    Retrieve data for multiple files in a single request.

    Limits:
    - Maximum 50 runs per request
    - Maximum 5000 points per run
    - Total response capped at ~50MB
    """
    if len(request.file_ids) > MAX_RUNS:
        raise HTTPException(
            400,
            f"Maximum {MAX_RUNS} runs per request. Received {len(request.file_ids)}."
        )
    # ... implementation with LTTB downsampling
```

**Verification**:
```bash
# Valid request
curl -X POST http://localhost:8000/api/data/bulk \
  -H "Content-Type: application/json" \
  -d '{"file_ids": ["uuid1", "uuid2", "uuid3"]}'

# Should return 400 for >50 runs
curl -X POST http://localhost:8000/api/data/bulk \
  -H "Content-Type: application/json" \
  -d '{"file_ids": ["uuid1", ... 51 uuids]}'
```

---

#### Chunk 2.2: Frontend Comparison Page Route
**Scope**: Create comparison page and basic structure

**Files to create**:
- `frontend/src/app/(dashboard)/analytics/compare/page.tsx`
- `frontend/src/features/comparison/components/comparison-page.tsx`
- `frontend/src/features/comparison/types/comparison.types.ts`

**Detailed tasks**:
- Create page route at /analytics/compare
- Accept run IDs from URL query params (?runs=uuid1,uuid2)
- Create basic page structure with header, toolbar, chart area, metadata area

**Verification**:
- Navigate to /analytics/compare?runs=test-uuid
- See basic page structure

---

#### Chunk 2.3: Frontend Bulk Data Hook
**Scope**: Create hook for fetching and caching comparison data

**Files to create**:
- `frontend/src/features/comparison/hooks/use-comparison-data.ts`
- `frontend/src/lib/api/endpoints/bulk-data.ts`

**Detailed tasks**:
- Create `getBulkData(fileIds, options)` API function
- Create `useComparisonData(runIds, metrics)` hook with React Query
- Handle loading, error, success states

**Verification**:
- Use hook in comparison page
- Verify data fetches correctly

---

#### Chunk 2.4: Frontend Small Multiples Grid
**Scope**: Create virtualized grid of mini-charts for comparison with accessible styling

**Files to create**:
- `frontend/src/features/comparison/components/small-multiples-grid.tsx`
- `frontend/src/features/comparison/components/mini-chart.tsx`
- `frontend/src/features/comparison/lib/color-palette.ts`

**Detailed tasks**:
- Create color palette generator with **pattern differentiation** for accessibility
- Create MiniChart component (simplified ECharts)
- Create SmallMultiplesGrid with react-window VariableSizeGrid
- Handle responsive layout (3-4 columns)

**Color palette with patterns** (for colorblind accessibility):
```typescript
interface SeriesStyle {
  color: string;
  lineStyle: 'solid' | 'dashed' | 'dotted';
  symbol: 'circle' | 'rect' | 'triangle' | 'diamond';
}

/**
 * Generate distinct styles for up to 24 series.
 * Uses color + pattern combinations for accessibility.
 *
 * Human perception can only distinguish ~12 colors reliably.
 * For 20+ runs, we combine 8 colors × 3 line styles.
 *
 * - First 8: solid lines with distinct colors
 * - Next 8: dashed lines with same colors
 * - Next 8: dotted lines with same colors
 */
export function getSeriesStyles(count: number): SeriesStyle[] {
  const baseColors = [
    '#5470c6', '#91cc75', '#fac858', '#ee6666',
    '#73c0de', '#3ba272', '#fc8452', '#9a60b4'
  ];

  const patterns: Array<'solid' | 'dashed' | 'dotted'> = ['solid', 'dashed', 'dotted'];
  const symbols: Array<'circle' | 'rect' | 'triangle' | 'diamond'> = [
    'circle', 'rect', 'triangle', 'diamond'
  ];

  const styles: SeriesStyle[] = [];
  for (let i = 0; i < count; i++) {
    styles.push({
      color: baseColors[i % baseColors.length],
      lineStyle: patterns[Math.floor(i / baseColors.length) % patterns.length],
      symbol: symbols[i % symbols.length]
    });
  }
  return styles;
}
```

**Verification**:
- Render grid with 6 test runs
- Verify virtualization (inspect DOM - only visible cells rendered)
- Verify distinct line patterns visible in overlay mode

---

#### Chunk 2.5: Frontend Overlay Chart Mode
**Scope**: Create single chart with all runs overlaid

**Files to create**:
- `frontend/src/features/comparison/components/overlay-chart.tsx`

**Detailed tasks**:
- Create ECharts configuration for multi-series line chart
- Color-code each series using palette
- Create interactive legend with run IDs
- Support zoom/pan with dataZoom

**Verification**:
- Switch to overlay mode
- See all runs on single chart
- Toggle series via legend

---

#### Chunk 2.6: Frontend Synchronized Zoom
**Scope**: Coordinate zoom/pan across all charts in grid mode with proper cleanup

**Files to create**:
- `frontend/src/features/comparison/hooks/use-synchronized-zoom.ts`
- `frontend/src/features/comparison/lib/chart-sync.ts`

**Detailed tasks**:
- Use ECharts `connect` API to link chart instances
- Create unique group ID for comparison session
- Handle zoom events to keep state in sync
- **Critical**: Add explicit cleanup in useEffect to prevent memory leaks

**Chart sync implementation with cleanup**:
```typescript
import * as echarts from 'echarts';
import { useEffect, useRef, useCallback } from 'react';

/**
 * Hook for synchronizing zoom/pan across multiple ECharts instances.
 * Properly cleans up connections on unmount to prevent memory leaks.
 */
export function useSynchronizedCharts(groupId: string) {
  const instancesRef = useRef<echarts.ECharts[]>([]);

  const registerChart = useCallback((instance: echarts.ECharts) => {
    if (!instancesRef.current.includes(instance)) {
      instancesRef.current.push(instance);
      echarts.connect(groupId);
    }
  }, [groupId]);

  const unregisterChart = useCallback((instance: echarts.ECharts) => {
    const idx = instancesRef.current.indexOf(instance);
    if (idx > -1) {
      instancesRef.current.splice(idx, 1);
    }
  }, []);

  // Cleanup on unmount - CRITICAL to prevent memory leaks
  useEffect(() => {
    return () => {
      instancesRef.current.forEach(instance => {
        if (!instance.isDisposed()) {
          instance.dispose();
        }
      });
      instancesRef.current = [];
    };
  }, [groupId]);

  return { registerChart, unregisterChart };
}
```

**Verification**:
- Display grid of 4+ charts
- Zoom on one chart, verify all charts zoom together
- Navigate away and back, verify no memory leaks (check browser dev tools)

---

#### Chunk 2.7: Frontend Comparison Toolbar
**Scope**: Create toolbar with metric selector and view toggle

**Files to create**:
- `frontend/src/features/comparison/components/comparison-toolbar.tsx`
- `frontend/src/features/comparison/hooks/use-comparison-state.ts`

**Detailed tasks**:
- Create state hook for selected metrics, view mode
- Build multi-select dropdown for metrics
- Build toggle button group for view mode (Grid | Overlay)
- Add export dropdown (PNG, CSV)

**Verification**:
- Select/deselect metrics
- Toggle between grid and overlay views

---

#### Chunk 2.8: Frontend Runs Table Integration
**Scope**: Add "Compare Selected" action to runs table

**Files to modify**:
- `frontend/src/features/runs/components/selection-toolbar.tsx`

**Detailed tasks**:
- Add "Compare Selected" button to selection toolbar
- Enable only when 2+ runs selected
- On click, navigate to /analytics/compare with selected run IDs

**Verification**:
- Select 3 runs in table
- Click "Compare Selected"
- Navigate to comparison page with those runs

---

#### Chunk 2.9: Frontend Comparison Metadata Table
**Scope**: Create summary table below charts showing run metadata

**Files to create**:
- `frontend/src/features/comparison/components/comparison-metadata.tsx`

**Detailed tasks**:
- Create AG-Grid table with run summaries
- Columns: Run ID, Duration, and aggregated metrics
- Row click highlights corresponding chart

**Verification**:
- Table shows all selected runs
- Aggregated metrics display

---

#### Chunk 2.10: URL State Persistence
**Scope**: Persist comparison state in URL for sharing

**Files to modify**:
- `frontend/src/features/comparison/hooks/use-comparison-state.ts`

**Detailed tasks**:
- Store runs in URL: `?runs=uuid1,uuid2,uuid3`
- Store selected metrics: `&metrics=ph,do,temp`
- Store view mode: `&view=grid` or `&view=overlay`
- Handle browser back/forward navigation

**Verification**:
- Change settings, refresh page - state persists
- Copy URL and open in new tab - same state

---

#### Chunk 2.11: Aggregated Metrics Endpoint
**Scope**: Provide summary statistics for comparison metadata table

**Files to create**:
- `backend/app/schemas/aggregates.py`

**Files to modify**:
- `backend/app/api/endpoints/data.py`

**Detailed tasks**:
- Create AggregateRequest and AggregateResponse schemas
- Implement `POST /api/data/aggregates` endpoint
- Support aggregation functions: mean, min, max, first, last, std
- Use SQL aggregates for efficiency (not Python)

**Schema definitions**:
```python
from pydantic import BaseModel
from typing import List, Dict, Optional, Literal
from uuid import UUID

class AggregateRequest(BaseModel):
    file_ids: List[UUID]
    metrics: List[str]
    aggregations: List[Literal['mean', 'min', 'max', 'first', 'last', 'std']] = ['mean']


class RunAggregate(BaseModel):
    file_id: UUID
    filename: str
    duration_hours: float
    aggregates: Dict[str, Dict[str, float]]  # {metric_code: {agg_name: value}}


class AggregateResponse(BaseModel):
    runs: List[RunAggregate]
```

**Endpoint implementation**:
```python
@router.post("/data/aggregates", response_model=AggregateResponse)
async def get_aggregates(
    request: AggregateRequest,
    db: Session = Depends(get_db)
) -> AggregateResponse:
    """
    Calculate aggregate statistics for multiple runs.

    Used by comparison metadata table to show summary columns like:
    - pH (Mean): 7.312
    - DO (Min): 25.4
    - Duration: 9d 13h
    """
    # Use SQL aggregates for efficiency
    # SELECT file_id, AVG(value_numeric), MIN(value_numeric), MAX(value_numeric)
    # FROM measurements
    # WHERE file_id IN (...) AND measurement_type_id IN (...)
    # GROUP BY file_id, measurement_type_id
```

**Verification**:
```bash
curl -X POST http://localhost:8000/api/data/aggregates \
  -H "Content-Type: application/json" \
  -d '{"file_ids": ["uuid1", "uuid2"], "metrics": ["ph", "do_percent"], "aggregations": ["mean", "min", "max"]}'
```

---

### Feature 3-5: Future Chunks (Outlined)

#### Feature 3: Dynamic Column Addition
- Chunk 3.1: Column configuration state hook
- Chunk 3.2: Add column dropdown UI
- Chunk 3.3: Backend aggregated metrics endpoint

#### Feature 4: Event Annotations
- Chunk 4.1: Event database model
- Chunk 4.2: Events CRUD API
- Chunk 4.3: Chart event markers
- Chunk 4.4: Event creation UI

#### Feature 5: Experiment Grouping
- Chunk 5.1: Experiment database model
- Chunk 5.2: Experiments CRUD API
- Chunk 5.3: Experiment list page
- Chunk 5.4: Experiment detail view

---

## Design Decisions

This section documents key architectural decisions made during roadmap review, including tradeoffs and potential gotchas.

### 1. Metric CRUD: Admin-Only Access

**Decision**: Metric library management (create/update/delete) is admin-only. Regular users can view metrics and upload data, but cannot modify the canonical metric definitions.

**Rationale**:
- Prevents duplicate/conflicting metric definitions from different users
- Maintains data consistency across the organization
- Reduces risk of metric "pollution" from typos or ad-hoc naming

**Tradeoffs**:
- Slower iteration on new metrics (requires admin action)
- May frustrate power users who want to add custom metrics quickly

**Mitigation**: Auto-created metrics (from unrecognized CSV columns) are flagged with `is_reviewed=False` and surfaced to admins for review. This balances usability with data quality.

**Gotcha**: Ensure admin role checking is implemented before deploying metric CRUD endpoints. Without auth, any user could modify metrics.

---

### 2. Unknown Metrics: Auto-Create with Review Flag

**Decision**: When CSV upload contains unrecognized column names, automatically create new MeasurementType entries with `is_reviewed=False`. Data is always preserved.

**Rationale**:
- **Never lose data** - blocking uploads frustrates users
- **Maintain quality** - `is_reviewed=False` flag alerts admins to review auto-created metrics
- **Enable workflow** - admins can merge duplicates, add aliases, or delete junk metrics

**Alternatives considered**:
1. *Block upload* - Too frustrating, prevents legitimate new data
2. *Store raw, map later* - Requires additional schema complexity (unmapped_measurements table)
3. *Silent auto-create* - No review = metric pollution over time

**Tradeoffs**:
- Potential for metric proliferation if many CSVs have unique column names
- Requires admin workflow to periodically review `is_reviewed=False` metrics

**Gotcha**: The `_standardize_name()` function generates codes from column names. Ensure it produces consistent, slug-like codes (lowercase, underscores) to minimize near-duplicates.

---

### 3. Ambiguous Matches: Use Best Match, Flag for Review

**Decision**: When metric resolution finds multiple candidates above 90% similarity threshold, use the highest-confidence match but include the column in `resolution_status.ambiguous` for user awareness.

**Rationale**:
- **Keep uploads flowing** - Don't block on edge cases
- **Preserve user awareness** - Ambiguous mappings are surfaced in response
- **Allow correction** - Users can re-upload or manually fix if needed

**Alternatives considered**:
1. *Show modal during upload* - Blocks the upload flow, bad UX for batch uploads
2. *Reject upload* - Too strict, frustrates users with near-matches
3. *Silent highest-confidence* - Users unaware of potential mismatches

**Tradeoffs**:
- Possible silent incorrect mapping if user ignores ambiguous warnings
- Requires frontend to display `resolution_status.ambiguous` clearly

**Gotcha**: The 90% threshold may need tuning. Too low = false positives, too high = missed matches. Consider making it configurable per-deployment.

---

### 4. Sub-Metrics: Junction Table vs JSONB

**Decision**: Use `metric_hierarchies` junction table instead of JSONB array in MeasurementType.

**Rationale**:
- **Referential integrity** - FK constraints ensure child metrics exist
- **Bidirectional queries** - Easy to find "all parents of metric X"
- **No denormalization** - Single source of truth for metric definitions

**Tradeoffs**:
- Additional table and joins required
- Slightly more complex queries for "get metric with children"

**Gotcha**: When deleting a metric, the `ON DELETE CASCADE` on `metric_hierarchies` will remove hierarchy relationships. This is intentional but may surprise users expecting soft-delete to preserve relationships.

---

### 5. Scalar Metrics: Separate Table

**Decision**: Non-timeseries metrics (e.g., final titer, batch duration) are stored in `run_metrics` table, not `measurements`.

**Rationale**:
- `measurements.time_hours` is non-nullable and required for timeseries data
- Scalar metrics don't have a time dimension
- Separate table allows different query patterns and indexing

**Tradeoffs**:
- Two tables to query for "all data about a run"
- Frontend must handle both timeseries and scalar data types

**Gotcha**: The `is_timeseries` flag on MeasurementType determines which table receives the data. If this flag is wrong, data goes to the wrong table.

---

### 6. Soft Delete for Metrics

**Decision**: DELETE `/api/metrics/{code}` sets `is_active=False` instead of removing the row.

**Rationale**:
- Preserves FK integrity (measurements reference measurement_type_id)
- Allows recovery of accidentally deleted metrics
- Maintains audit trail

**Tradeoffs**:
- "Deleted" metrics still exist in database, consuming space
- Queries must filter `WHERE is_active = true` (handled by default in API)

**Gotcha**: If a metric is soft-deleted but later a new metric with the same code is needed, the old one must be hard-deleted first (admin action) or the new one needs a different code.

---

## References


### Key Files in Codebase
- Backend models: `backend/app/models/domain.py`
- CSV processor: `backend/app/core/csv_processor.py`
- Analytics components: `frontend/src/features/analytics/`
- Runs table: `frontend/src/features/runs/`

### Related Documentation
- API documentation: `backend/docs/API.md`
- Development guide: `CLAUDE.md`
- Frontend README: `frontend/README.md`
