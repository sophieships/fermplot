/**
 * Type-level guard on `RunDataParams.metrics`.
 *
 * `getData` spreads its params into the query string, so `metrics: []` serializes as no
 * `metrics` key at all and the server reads that as "every metric" -- the opposite of the
 * empty selection the caller wrote. The non-empty tuple type is what makes that
 * unrepresentable, and only typecheck can enforce it: as a vitest case the assertion
 * passed at runtime whatever the type said.
 *
 * `tsc --noEmit` (`bun run typecheck`, run by `make ci-frontend`) checks this file. Vitest
 * does not collect `*.test-d.ts`, so nothing here runs as a unit test.
 */
import { expectTypeOf } from 'vitest';
import type { RunDataParams } from '../runs';

// Loosening `metrics` to `string[]` makes the assignment legal, which leaves this
// directive unused -- itself a typecheck error.
// @ts-expect-error Empty metrics would serialize as omission and accidentally select all.
export const emptyMetricsIsUnrepresentable: RunDataParams = { metrics: [] };

expectTypeOf<{ metrics: [] }>().not.toExtend<RunDataParams>();
expectTypeOf<{ metrics: string[] }>().not.toExtend<RunDataParams>();
expectTypeOf<{ metrics: ['pH'] }>().toExtend<RunDataParams>();
expectTypeOf<{ metrics: ['pH', 'DO percent'] }>().toExtend<RunDataParams>();
