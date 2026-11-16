import { describe, expect, it } from 'vitest';
import type { z } from 'zod';
import { effectsPayload } from './study-effects-fixtures';
import {
  EffectsRefusalReasonSchema,
  EffectsScaleSchema,
  StudyEffectsReadSchema,
  WithheldReasonSchema,
} from '../study-effects.schema';
import { expectSnapshotVocabulary, type SnapshotLocation } from './openapi-snapshot';

const vocabularies: [string, z.ZodType, SnapshotLocation][] = [
  ['refusal reason', EffectsRefusalReasonSchema, { schema: 'EffectsRefusal', property: 'reason' }],
  ['withheld reason', WithheldReasonSchema, { schema: 'ResponseEffects', property: 'withheld' }],
  ['scale', EffectsScaleSchema, { schema: 'ResponseEffects', property: 'scale' }],
  ['fit scale', EffectsScaleSchema, { schema: 'EffectsFit', property: 'scale' }],
];

describe('StudyEffectsReadSchema', () => {
  it('parses a read the backend models serialised', () => {
    const read = StudyEffectsReadSchema.parse(effectsPayload);
    expect(read.responses.map((response) => response.outcome)).toEqual([
      'fitted',
      'fitted',
      'refused',
      'withheld',
    ]);
  });

  it('refuses an outcome that carries another outcome’s detail', () => {
    const read = StudyEffectsReadSchema.parse(effectsPayload);
    const [fitted] = read.responses;
    expect(
      StudyEffectsReadSchema.safeParse({
        ...read,
        responses: [{ ...fitted, withheld: 'no_current_values' }],
      }).success
    ).toBe(false);
  });

  it('requires the output unit and every unit name', () => {
    const read = StudyEffectsReadSchema.parse(effectsPayload);
    const [fitted] = read.responses;
    if (fitted.outcome !== 'fitted') throw new Error('the fixture starts with a fit');
    const [first, ...others] = fitted.fit.units;
    for (const response of [
      { ...fitted, output_unit: undefined },
      { ...fitted, fit: { ...fitted.fit, units: [{ ...first, unit_name: undefined }, ...others] } },
    ]) {
      expect(StudyEffectsReadSchema.safeParse({ ...read, responses: [response] }).success).toBe(
        false
      );
    }
  });

  it.each(vocabularies)('keeps the %s vocabulary of the OpenAPI snapshot', (_, schema, location) =>
    expectSnapshotVocabulary(schema, location)
  );
});
