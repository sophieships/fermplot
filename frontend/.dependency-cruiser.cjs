// Each exception is its own entry so the depcruise_ignores metric counts it.
const knownCycles = [
  { pathNot: "^src/components/charts/(event-label-placement|run-event-markers)\\.ts$" },
  {
    pathNot:
      "^src/features/comparison/(hooks/use-comparison-params|lib/compare-alignment|lib/compare-cohort)\\.ts$",
  },
  { pathNot: "^src/features/comparison/lib/(comparison-warnings|comparison-empty-state)\\.ts$" },
];

const validationOutsideImports = [
  { pathNot: "^src/lib/validation/runs\\.schema\\.ts$" },
  { pathNot: "^src/lib/validation/__tests__/artifacts\\.schema\\.test\\.ts$" },
  { pathNot: "^src/lib/validation/__tests__/completion-manifest\\.schema\\.test\\.ts$" },
  { pathNot: "^src/lib/validation/__tests__/runs\\.schema\\.test\\.ts$" },
];

/** @type {import('dependency-cruiser').IConfiguration} */
module.exports = {
  forbidden: [
    {
      name: "no-circular",
      severity: "error",
      from: { pathNot: knownCycles.flatMap(Object.values) },
      to: { circular: true },
    },
    {
      name: "validation-imports-only-validation",
      severity: "error",
      from: {
        path: "^src/lib/validation/",
        pathNot: validationOutsideImports.flatMap(Object.values),
      },
      to: { path: "^src/(?!lib/validation/)" },
    },
  ],
  options: {
    doNotFollow: { path: "node_modules" },
    exclude: { path: "(^|/)(node_modules|\\.next)/" },
    tsPreCompilationDeps: true,
    tsConfig: { fileName: "tsconfig.json" },
  },
};
