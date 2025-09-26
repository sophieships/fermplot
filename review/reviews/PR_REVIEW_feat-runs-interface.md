<!-- SECTION: Executive Summary -->
1. **Executive Summary**
- Not ready to merge; two HIGH issues block deployment.
- Runs view can crash at first render when storage APIs are unavailable (Safari Private Mode, locked-down labs).
- AG Grid rows omit field values, so core sorting/filtering silently stop working.
- Strong directional work (tests, UX polish) once blockers are addressed.

<!-- SECTION: Findings Table -->
2. **Findings Table**  
| id | severity | priority | path:lines | evidence | impact | effort | fix summary |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AG-001 | HIGH | MUST | frontend/src/features/runs/runs-view.tsx:65 | `const [density] = useState(() => { … return (localStorage.getItem('runs_density')` (no try/catch) | Safari private window/blocked storage throws `SecurityError`, React render fails, runs page unusable | S | Guard `localStorage.getItem` in try/catch and fall back to default |
| AG-002 | HIGH | MUST | frontend/src/features/runs/components/runs-table.tsx:160 (**CROSS-FILE IMPACT**) | Column defs read `params.data?.data?.runNumber` etc. while grouped rows are built as `{ rowType: 'data', data: run }` with no top-level fields (`frontend/src/features/runs/lib/grouping.ts:170`) | Grid `field` values resolve `undefined`, so sorting/filtering and filter menus all break — major UX regression | M | Expose actual values (e.g. via `valueGetter`s) so AG Grid can sort/filter real data |

<!-- SECTION: Proposed Diffs -->
3. **Proposed Diffs**  
```diff
diff --git a/frontend/src/features/runs/runs-view.tsx b/frontend/src/features/runs/runs-view.tsx
@@
-  const [density] = useState<'comfortable' | 'compact'>(() => {
-    if (typeof window === 'undefined') return 'comfortable';
-    return (localStorage.getItem('runs_density') as 'comfortable' | 'compact') || 'comfortable';
-  });
+  const [density] = useState<'comfortable' | 'compact'>(() => {
+    if (typeof window === 'undefined') {
+      return 'comfortable';
+    }
+
+    try {
+      return (localStorage.getItem('runs_density') as 'comfortable' | 'compact') ?? 'comfortable';
+    } catch {
+      return 'comfortable';
+    }
+  });
```
```diff
diff --git a/frontend/src/features/runs/components/runs-table.tsx b/frontend/src/features/runs/components/runs-table.tsx
@@
-  ExternalFilterModule,
-  ICellRendererParams,
-  ModuleRegistry,
+  ExternalFilterModule,
+  ICellRendererParams,
+  ModuleRegistry,
   NumberFilterModule,
   PaginationModule,
   RowSelectionModule,
   RowStyleModule,
-  TextFilterModule,
+  TextFilterModule,
+  ValueGetterParams,
@@
 function MeasurementCellRenderer({ data, colDef }: ICellRendererParams) {
@@
 }
 
+function getMeasurementLatestValue(params: ValueGetterParams, code: string) {
+  if (params.data?.rowType !== 'data') return null;
+  const measurement = params.data?.data?.measurements?.find((m: { code: string }) => m.code === code);
+  return measurement?.latestValue ?? null;
+}
+
 // Status badge renderer
 function StatusCellRenderer({ data }: ICellRendererParams) {
@@
       {
         field: 'runNumber',
         headerName: 'Run',
         flex: 2.7,
         minWidth: 120,
         cellClass: 'font-medium',
+        valueGetter: (params: ValueGetterParams) => {
+          if (params.data?.rowType !== 'data') return null;
+          return params.data?.data?.runNumber ?? null;
+        },
         cellRenderer: (params: ICellRendererParams) => {
           if (params.data?.rowType === 'group') {
             return <GroupHeaderRenderer {...params} onToggleGroup={onToggleGroup} />;
           }
           return params.data?.data?.runNumber || '';
@@
         field: 'status',
         headerName: 'Status',
         flex: 1,
         minWidth: 100,
+        valueGetter: (params: ValueGetterParams) => {
+          if (params.data?.rowType !== 'data') return null;
+          return params.data?.data?.status ?? null;
+        },
         cellRenderer: (params: ICellRendererParams) => {
           if (params.data?.rowType === 'group') return null;
           return <StatusCellRenderer {...params} />;
         }
       },
@@
         field: 'duration',
         headerName: 'Duration',
         flex: 1.1,
         minWidth: 100,
+        valueGetter: (params: ValueGetterParams) => {
+          if (params.data?.rowType !== 'data') return null;
+          const duration = params.data?.data?.duration;
+          if (!duration) return null;
+          return duration.days * 1440 + duration.hours * 60 + duration.minutes;
+        },
         cellRenderer: (params: ICellRendererParams) => {
           if (params.data?.rowType === 'group') return null;
           const duration = params.data?.data?.duration;
           if (!duration) return '--';
           return formatDuration(duration);
@@
         field: 'cellLine',
         headerName: 'Cell Line',
         flex: 1,
         minWidth: 100,
+        valueGetter: (params: ValueGetterParams) => {
+          if (params.data?.rowType !== 'data') return null;
+          return params.data?.data?.cellLine ?? null;
+        },
         cellRenderer: (params: ICellRendererParams) => {
           if (params.data?.rowType === 'group') return null;
           return params.data?.data?.cellLine || '';
         }
       },
@@
         field: 'vesselVolume',
         headerName: 'Volume',
         flex: 0.8,
         minWidth: 80,
+        valueGetter: (params: ValueGetterParams) => {
+          if (params.data?.rowType !== 'data') return null;
+          return params.data?.data?.vesselVolume ?? null;
+        },
         cellRenderer: (params: ICellRendererParams) => {
           if (params.data?.rowType === 'group') return null;
           const volume = params.data?.data?.vesselVolume;
           return volume ? `${volume}L` : '';
         }
@@
         field: 'processControl',
         headerName: 'Control',
         flex: 1.1,
         minWidth: 110,
+        valueGetter: (params: ValueGetterParams) => {
+          if (params.data?.rowType !== 'data') return null;
+          return params.data?.data?.processControl ?? null;
+        },
         cellRenderer: (params: ICellRendererParams) => {
           if (params.data?.rowType === 'group') return null;
           const value = params.data?.data?.processControl;
           if (!value) return '';
           return value.charAt(0).toUpperCase() + value.slice(1).replace('_', '-');
         }
       }
     ];
@@
         field: 'measurement_od_600',
         headerName: 'OD600',
         flex: 0.9,
         minWidth: 85,
+        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'od_600'),
         cellRenderer: MeasurementCellRenderer
       },
       {
         field: 'measurement_do',
         headerName: 'DO (%)',
         flex: 0.9,
         minWidth: 85,
+        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'do'),
         cellRenderer: MeasurementCellRenderer
       },
       {
         field: 'measurement_ph',
         headerName: 'pH',
         flex: 0.8,
         minWidth: 75,
+        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'ph'),
         cellRenderer: MeasurementCellRenderer
       },
       {
         field: 'measurement_glucose',
         headerName: 'Glucose',
         flex: 0.9,
         minWidth: 85,
+        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'glucose'),
         cellRenderer: MeasurementCellRenderer
       },
       {
         field: 'measurement_product_concentration',
         headerName: 'Titer',
         flex: 0.9,
         minWidth: 85,
+        valueGetter: (params: ValueGetterParams) => getMeasurementLatestValue(params, 'product_concentration'),
         cellRenderer: MeasurementCellRenderer
       }
     ];
```

<!-- SECTION: Verification Plan -->
4. **Verification Plan**  
- `npm install` (if deps changed) and `npm run lint` in `frontend` — should pass.
- `npm run test -- --runInBand` in `frontend` — all Vitest suites green.
- Manual smoke: launch frontend, load `/runs` in Safari Private and normal mode; page should render without crashing, density defaults to comfortable.
- In `/runs`, toggle column sorting and open filter menus; verify ordering changes and filter text input now filters rows (e.g., sort by Status, filter Run contains `BPR-2024-001`).

<!-- SECTION: Operability / DevOps Notes -->
5. **Operability/DevOps Notes**  
- No additional ops concerns once blockers resolved.

<!-- SECTION: Frontend Runtime Checks -->
6. **Frontend Runtime Checks**  
- Sidebar navigation correctly exposes `/runs`; primary runtime blockers are captured in findings above.

<!-- SECTION: Docs / Changelog Snippets -->
7. **Docs/Changelog Snippets**  
- None required after fixes.

<!-- SECTION: Assumptions & Follow-ups -->
8. **Assumptions & Follow-ups**  
- None.

<!-- SECTION: Rubric Self-Score -->
9. **Rubric Self-Score (0–5 each)** — completed after review  
- Security & Correctness: 5  
- Actionability & Specificity: 5  
- Operability/DevOps: 4  
- Frontend Runtime Readiness: 4  
- Prioritization & Risk Framing: 5  
- Evidence & Verification Steps: 5  
- Clarity & Structure: 5

<!-- SECTION: Machine-Readable Tail (YAML) -->
10. **Machine-Readable Tail (YAML)**  
```yaml
machine_readable:
  rubric_scores:
    security_correctness: 5
    actionability_specificity: 5
    operability_devops: 4
    frontend_runtime_readiness: 4
    prioritization_risk: 5
    evidence_verification: 5
    clarity_structure: 5
  findings:
    - id: AG-001
      severity: HIGH
      priority: MUST
      path: frontend/src/features/runs/runs-view.tsx
      start_line: 65
      end_line: 69
    - id: AG-002
      severity: HIGH
      priority: MUST
      path: frontend/src/features/runs/components/runs-table.tsx
      start_line: 160
      end_line: 245
      cross_file:
        path: frontend/src/features/runs/lib/grouping.ts
        start_line: 170
        end_line: 175
```
