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

## Implementation Timeline

### Phase 1: Foundation (Weeks 1-3)

**Week 1: Metric Library Backend**
- [ ] Extend MeasurementType model with new fields
- [ ] Create Alembic migration
- [ ] Implement metrics CRUD endpoints
- [ ] Create MetricResolver service
- [ ] Seed database with common bioprocess metrics

**Week 2: Metric Library Frontend**
- [ ] Build metrics list page
- [ ] Implement metric detail panel
- [ ] Create alternative names editor
- [ ] Add sub-metrics drag-to-reorder
- [ ] Connect to backend API

**Week 3: CSV Integration**
- [ ] Integrate MetricResolver into CSV processor
- [ ] Add "unmapped columns" warning in upload
- [ ] Create column mapping UI for unmapped columns
- [ ] Write integration tests

### Phase 2: Multi-Run Comparison (Weeks 4-6)

**Week 4: Backend & Basic UI**
- [ ] Implement bulk data endpoint
- [ ] Create comparison page route
- [ ] Build run selection from runs table
- [ ] Implement basic small multiples grid

**Week 5: Advanced Features**
- [ ] Add virtualization for 20+ runs
- [ ] Implement overlay mode
- [ ] Add synchronized zoom/pan
- [ ] Create metric selector toolbar

**Week 6: Polish & Testing**
- [ ] Add export functionality
- [ ] Implement URL state persistence
- [ ] Performance testing with 50+ runs
- [ ] Write E2E tests

### Phase 3: Enhanced Features (Weeks 7-10)
- Dynamic column addition
- Event annotations
- Experiment grouping

### Phase 4: Advanced Analytics (Weeks 11+)
- SPC control charts
- Data lineage
- Custom formulas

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
