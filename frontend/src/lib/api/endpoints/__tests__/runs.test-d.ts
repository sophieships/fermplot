// `metrics: []` would serialize as no `metrics` key, which the server treats as every metric;
// the non-empty tuple type makes that unrepresentable. Only `tsc --noEmit` checks this file;
// vitest does not collect `*.test-d.ts`.
import { expectTypeOf } from 'vitest';
import type { RunDataParams } from '../runs';

// Loosening `metrics` to `string[]` leaves the directive below unused, itself a typecheck error.
// @ts-expect-error Empty metrics would serialize as omission and accidentally select all.
export const emptyMetricsIsUnrepresentable: RunDataParams = { metrics: [] };

expectTypeOf<{ metrics: [] }>().not.toExtend<RunDataParams>();
expectTypeOf<{ metrics: string[] }>().not.toExtend<RunDataParams>();
expectTypeOf<{ metrics: ['pH'] }>().toExtend<RunDataParams>();
expectTypeOf<{ metrics: ['pH', 'DO percent'] }>().toExtend<RunDataParams>();
