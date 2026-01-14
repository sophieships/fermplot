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
GET /api/data/bulk
Query Parameters:
  - file_ids: comma-separated UUIDs (required)
  - metrics: comma-separated metric codes (optional, defaults to all)
  - interpolated: boolean (optional, default false)
  - max_points: integer (optional, default 1000 per run)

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
  "time_range": { "min": 0, "max": 240 }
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
MetricDefinition:
├── code: string (unique, e.g., "ph_online")
├── display_name: string ("Online pH")
├── description: string (optional)
├── category: enum (process_variable, offline_assay, calculated, derived)
├── default_unit: Unit reference
├── base_unit: Unit reference (for conversions)
├── molar_mass: float (for concentration conversions)
├── is_timeseries: boolean
├── validation_range: { min, max } (optional)
├── alternative_names: string[] (for CSV column matching)
│   └── ["pH_PV", "pH_PV_Primary", "pH_online", "Online pH Process Value"]
├── sub_metrics: MetricDefinition[] (hierarchical, priority-ordered)
│   └── [
│         { code: "ph_pv_primary", display_name: "pH PV Primary", ... },
│         { code: "ph_pv_secondary", display_name: "pH PV Secondary", ... }
│       ]
└── metadata_schema: JSON Schema (for additional fields)
```

##### Metric Categories

| Category | Description | Examples |
|----------|-------------|----------|
| `process_variable` | Online sensors, continuous | pH, DO, Temperature, Agitation |
| `offline_assay` | Lab measurements, discrete | Titer, VCD, Glucose, Lactate |
| `calculated` | Derived from process variables | OUR, CER, RQ |
| `derived` | User-defined formulas | Specific productivity, Yield |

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
def resolve_metric(column_name: str) -> Optional[MetricDefinition]:
    """
    Resolution priority:
    1. Exact match on code
    2. Exact match on display_name
    3. Case-insensitive match on alternative_names
    4. Fuzzy match on alternative_names (>90% similarity)
    5. Return None (unmapped - user can configure later)
    """
    # Normalize input
    normalized = normalize_column_name(column_name)

    # Try exact matches first
    for metric in metrics_library:
        if metric.code == normalized:
            return metric
        if metric.display_name.lower() == normalized.lower():
            return metric
        for alias in metric.alternative_names:
            if alias.lower() == normalized.lower():
                return metric

    # Fuzzy matching for near-matches
    for metric in metrics_library:
        for alias in metric.alternative_names:
            if fuzz.ratio(alias.lower(), normalized.lower()) > 90:
                return metric

    return None
```

#### API Specifications

##### Metrics CRUD

```
GET /api/metrics
  Query: category, search, limit, offset
  Response: { metrics: MetricDefinition[], total: number }

GET /api/metrics/{code}
  Response: MetricDefinition

POST /api/metrics
  Body: MetricDefinition (without code, auto-generated)
  Response: MetricDefinition

PUT /api/metrics/{code}
  Body: Partial<MetricDefinition>
  Response: MetricDefinition

DELETE /api/metrics/{code}
  Response: 204 No Content
```

##### Metric Resolution

```
POST /api/metrics/resolve
  Body: { column_names: string[] }
  Response: {
    resolved: { [column_name]: MetricDefinition },
    unresolved: string[]
  }
```

#### Database Schema

```sql
-- Extend existing measurement_types table
ALTER TABLE measurement_types ADD COLUMN IF NOT EXISTS
    alternative_names JSONB DEFAULT '[]',
    sub_metrics JSONB DEFAULT '[]',
    molar_mass FLOAT,
    is_timeseries BOOLEAN DEFAULT true,
    metadata_schema JSONB;

-- Create metric_aliases view for efficient lookup
CREATE MATERIALIZED VIEW metric_aliases AS
SELECT
    mt.id,
    mt.code,
    mt.name as display_name,
    unnest(mt.alternative_names) as alias
FROM measurement_types mt
WITH DATA;

CREATE INDEX idx_metric_aliases_alias ON metric_aliases(lower(alias));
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
| State management | React Query | Caching, background refresh, optimistic updates |
| Drag-and-drop | dnd-kit | Already in use for dashboard widgets |
| Fuzzy matching | python-Levenshtein | Fast string similarity for metric resolution |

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
- Add `alternative_names: Mapped[Optional[list]] = mapped_column(JSONB, default=[])` - array of strings for CSV column matching
- Add `sub_metrics: Mapped[Optional[dict]] = mapped_column(JSONB, default=[])` - array of metric objects with priority ordering
- Add `molar_mass: Mapped[Optional[float]] = mapped_column(Float)` - for concentration unit conversions
- Add `is_timeseries: Mapped[bool] = mapped_column(Boolean, default=True)` - distinguish time-series from scalar metrics
- Add `metadata_schema: Mapped[Optional[dict]] = mapped_column(JSONB)` - JSON Schema for custom fields
- Add `category: Mapped[Optional[str]] = mapped_column(String(50))` - one of: process_variable, offline_assay, calculated, derived

**Verification**:
```bash
cd backend && python -c "from app.models.domain import MeasurementType; print('OK')"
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
**Scope**: Create request/response schemas for metrics endpoints

**Files to create**:
- `backend/app/schemas/metrics.py`

**Detailed tasks**:
- Create `MetricBase` schema with common fields
- Create `MetricCreate` schema (without id/code)
- Create `MetricUpdate` schema (all fields optional)
- Create `MetricResponse` schema (includes id, code, timestamps)
- Create `MetricListResponse` schema with pagination
- Create `MetricResolveRequest` schema (list of column names)
- Create `MetricResolveResponse` schema (resolved + unresolved)

**Schema structure**:
```python
class MetricBase(BaseModel):
    display_name: str
    description: Optional[str] = None
    category: Literal["process_variable", "offline_assay", "calculated", "derived"]
    default_unit_id: Optional[UUID] = None
    molar_mass: Optional[float] = None
    is_timeseries: bool = True
    alternative_names: list[str] = []
    sub_metrics: list[dict] = []
    validation_min: Optional[float] = None
    validation_max: Optional[float] = None
```

**Verification**:
```bash
cd backend && python -c "from app.schemas.metrics import MetricCreate, MetricResponse; print('OK')"
```

---

#### Chunk 1.4: Metrics CRUD API Endpoints
**Scope**: Implement REST endpoints for metric management

**Files to create**:
- `backend/app/api/endpoints/metrics.py`

**Files to modify**:
- `backend/app/api/router.py` (add metrics router)

**Detailed tasks**:
- Implement `GET /api/metrics` - list metrics with filtering by category, search term
- Implement `GET /api/metrics/{code}` - get single metric by code
- Implement `POST /api/metrics` - create new metric (auto-generate code from display_name)
- Implement `PUT /api/metrics/{code}` - update existing metric
- Implement `DELETE /api/metrics/{code}` - soft delete or remove metric
- Add router to main API router

**Endpoint details**:
```python
@router.get("/", response_model=MetricListResponse)
async def list_metrics(
    category: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """List metrics with optional filtering."""

@router.get("/{code}", response_model=MetricResponse)
async def get_metric(code: str, db: Session = Depends(get_db)):
    """Get a single metric by code."""

@router.post("/", response_model=MetricResponse, status_code=201)
async def create_metric(metric: MetricCreate, db: Session = Depends(get_db)):
    """Create a new metric definition."""

@router.put("/{code}", response_model=MetricResponse)
async def update_metric(code: str, metric: MetricUpdate, db: Session = Depends(get_db)):
    """Update an existing metric."""

@router.delete("/{code}", status_code=204)
async def delete_metric(code: str, db: Session = Depends(get_db)):
    """Delete a metric."""
```

**Verification**:
```bash
cd backend && pytest tests/api/test_metrics.py -v
```

---

#### Chunk 1.5: Metric Resolver Service
**Scope**: Create service for resolving CSV column names to canonical metrics

**Files to create**:
- `backend/app/services/__init__.py` (if not exists)
- `backend/app/services/metric_resolver.py`

**Detailed tasks**:
- Create `MetricResolver` class with constructor taking db session
- Implement `_load_aliases()` to cache all metric codes, names, and aliases
- Implement `_normalize(column_name)` to standardize input (lowercase, strip, remove units)
- Implement `resolve(column_name)` with priority: exact code → exact name → case-insensitive alias → fuzzy match
- Implement `resolve_batch(column_names)` for multiple columns
- Add fuzzy matching using Levenshtein distance (threshold 90%)

**Full implementation**:
```python
from typing import Dict, List, Optional
from sqlalchemy.orm import Session
from rapidfuzz import fuzz
from app.models.domain import MeasurementType

class MetricResolver:
    """Resolve CSV column names to canonical metric definitions."""

    def __init__(self, db: Session):
        self.db = db
        self._exact_cache: Dict[str, MeasurementType] = {}
        self._metrics: List[MeasurementType] = []
        self._load()

    def _load(self):
        """Load all metrics and build lookup caches."""
        self._metrics = self.db.query(MeasurementType).all()
        for metric in self._metrics:
            self._exact_cache[metric.code.lower()] = metric
            self._exact_cache[metric.name.lower()] = metric
            for alias in metric.alternative_names or []:
                self._exact_cache[alias.lower()] = metric

    def _normalize(self, column_name: str) -> str:
        """Normalize column name for matching."""
        import re
        name = re.sub(r'\s*\([^)]*\)\s*$', '', column_name)
        return name.strip().lower()

    def resolve(self, column_name: str) -> Optional[MeasurementType]:
        """Resolve a column name to a metric definition."""
        normalized = self._normalize(column_name)
        if normalized in self._exact_cache:
            return self._exact_cache[normalized]

        best_match = None
        best_score = 0
        for metric in self._metrics:
            for alias in [metric.code, metric.name] + (metric.alternative_names or []):
                score = fuzz.ratio(normalized, alias.lower())
                if score > best_score and score >= 90:
                    best_score = score
                    best_match = metric
        return best_match

    def resolve_batch(self, column_names: List[str]) -> Dict[str, Optional[MeasurementType]]:
        """Resolve multiple column names."""
        return {name: self.resolve(name) for name in column_names}
```

**Verification**:
```bash
cd backend && pytest tests/services/test_metric_resolver.py -v
```

---

#### Chunk 1.6: Metric Resolution API Endpoint
**Scope**: Add endpoint for resolving column names to metrics

**Files to modify**:
- `backend/app/api/endpoints/metrics.py`

**Detailed tasks**:
- Add `POST /api/metrics/resolve` endpoint
- Accept list of column names in request body
- Return object with `resolved` (column→metric mapping) and `unresolved` (list of unmapped columns)

**Verification**:
```bash
curl -X POST http://localhost:8000/api/metrics/resolve \
  -H "Content-Type: application/json" \
  -d '{"column_names": ["pH", "DO (%)", "Unknown Column"]}'
```

---

#### Chunk 1.7: Seed Database with Common Metrics
**Scope**: Create seed data for standard bioprocess metrics

**Files to create**:
- `backend/app/db/seeds/__init__.py`
- `backend/app/db/seeds/metrics.py`

**Detailed tasks**:
- Define process variables: pH, DO, Temperature, Agitation, Pressure, Air Flow, O2 Flow
- Define offline assays: Product Titer, VCD, Viability, Glucose, Lactate, Ammonia, Osmolality
- Define calculated metrics: OUR, CER, RQ, kLa
- Include alternative_names for each (common variations from different bioreactor vendors)
- Create `seed_metrics(db: Session)` function

**Seed data example**:
```python
COMMON_METRICS = [
    {
        "code": "ph_online",
        "name": "Online pH",
        "category": "process_variable",
        "is_timeseries": True,
        "alternative_names": ["pH", "pH_PV", "pH_PV_Primary", "pH_online", "Online pH Process Value"]
    },
    {
        "code": "do_percent",
        "name": "Dissolved Oxygen",
        "category": "process_variable",
        "is_timeseries": True,
        "alternative_names": ["DO", "DO (%)", "Dissolved oxygen (%)", "DO_PV", "pO2"]
    },
    # ... more metrics
]
```

**Verification**:
```bash
cd backend && python -c "from app.db.seeds.metrics import seed_metrics; print('OK')"
```

---

#### Chunk 1.8: Integrate Resolver into CSV Processor
**Scope**: Use MetricResolver during CSV upload to normalize column names

**Files to modify**:
- `backend/app/core/csv_processor.py`
- `backend/app/api/endpoints/upload.py`

**Detailed tasks**:
- Import MetricResolver in csv_processor.py
- After parsing column headers, resolve each to canonical metric
- Store resolved metric_type_id on each measurement
- Track unresolved columns in processing result
- Update upload response to include `unmapped_columns` list

**Verification**:
- Upload CSV with known metric names → verify metrics are linked
- Upload CSV with unknown column → verify it appears in unmapped_columns

---

#### Chunk 1.9: Frontend API Client for Metrics
**Scope**: Add metrics endpoints to frontend API client

**Files to create**:
- `frontend/src/lib/api/endpoints/metrics.ts`

**Files to modify**:
- `frontend/src/lib/api/client.ts`

**Detailed tasks**:
- Define TypeScript types matching backend schemas
- Implement `getMetrics(params)`, `getMetric(code)`, `createMetric(data)`, `updateMetric(code, data)`, `deleteMetric(code)`
- Add Zod schemas for response validation

**Types**:
```typescript
export interface Metric {
  id: string;
  code: string;
  display_name: string;
  description?: string;
  category: 'process_variable' | 'offline_assay' | 'calculated' | 'derived';
  default_unit_id?: string;
  molar_mass?: number;
  is_timeseries: boolean;
  alternative_names: string[];
  sub_metrics: SubMetric[];
}
```

**Verification**:
```bash
cd frontend && bun run test -- --grep "metrics"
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
**Scope**: Create endpoint for fetching data from multiple runs at once

**Files to modify**:
- `backend/app/api/endpoints/data.py`

**Files to create**:
- `backend/app/schemas/bulk_data.py`

**Detailed tasks**:
- Create BulkDataRequest and BulkDataResponse schemas
- Implement `GET /api/data/bulk` endpoint
- Accept comma-separated file_ids as query parameter
- Return unified response with all runs

**Endpoint signature**:
```python
@router.get("/bulk", response_model=BulkDataResponse)
async def get_bulk_data(
    file_ids: str = Query(..., description="Comma-separated file UUIDs"),
    metrics: Optional[str] = Query(None),
    interpolated: bool = Query(False),
    max_points: int = Query(1000, ge=100, le=5000),
    db: Session = Depends(get_db)
) -> BulkDataResponse:
```

**Verification**:
```bash
curl "http://localhost:8000/api/data/bulk?file_ids=uuid1,uuid2,uuid3"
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
**Scope**: Create virtualized grid of mini-charts for comparison

**Files to create**:
- `frontend/src/features/comparison/components/small-multiples-grid.tsx`
- `frontend/src/features/comparison/components/mini-chart.tsx`
- `frontend/src/features/comparison/lib/color-palette.ts`

**Detailed tasks**:
- Create color palette generator for 20+ distinct colors
- Create MiniChart component (simplified ECharts)
- Create SmallMultiplesGrid with react-window VariableSizeGrid
- Handle responsive layout (3-4 columns)

**Verification**:
- Render grid with 6 test runs
- Verify virtualization (inspect DOM - only visible cells rendered)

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
**Scope**: Coordinate zoom/pan across all charts in grid mode

**Files to create**:
- `frontend/src/features/comparison/hooks/use-synchronized-zoom.ts`
- `frontend/src/features/comparison/lib/chart-sync.ts`

**Detailed tasks**:
- Use ECharts `connect` API to link chart instances
- Create unique group ID for comparison session
- Handle zoom events to keep state in sync

**Verification**:
- Display grid of 4+ charts
- Zoom on one chart, verify all charts zoom together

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
