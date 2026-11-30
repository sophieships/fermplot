import { readFileSync } from 'node:fs';
import path from 'node:path';
import { expect } from 'vitest';
import { z } from 'zod';

type JsonSchema = {
  $ref?: string;
  enum?: unknown[];
  const?: unknown;
  type?: string;
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  oneOf?: JsonSchema[];
  minLength?: number;
  maxLength?: number;
  properties?: Record<string, JsonSchema>;
};
type Parameter = { name: string; schema: JsonSchema };
type Document = {
  paths: Record<string, Record<string, { parameters?: Parameter[] }>>;
  components: { schemas: Record<string, JsonSchema> };
};

const document: Document = JSON.parse(
  readFileSync(
    path.resolve(__dirname, '../../../../../docs/contracts/fixtures/golden/openapi.json'),
    'utf8'
  )
);

export type SnapshotLocation =
  | { schema: string; property: string }
  | { path: string; method: string; parameter: string };

function resolve(schema: JsonSchema): JsonSchema {
  return schema.$ref ? resolve(document.components.schemas[schema.$ref.split('/').pop()!]) : schema;
}

function locate(location: SnapshotLocation): JsonSchema {
  if ('schema' in location) {
    const property = resolve(document.components.schemas[location.schema]).properties?.[
      location.property
    ];
    if (!property)
      throw new Error(`${location.schema}.${location.property} is not in the snapshot`);
    return property;
  }
  const parameter = document.paths[location.path]?.[location.method]?.parameters?.find(
    (candidate) => candidate.name === location.parameter
  );
  if (!parameter)
    throw new Error(
      `${location.method} ${location.path} ?${location.parameter} is not in the snapshot`
    );
  return parameter.schema;
}

function values(schema: JsonSchema): unknown[] {
  const resolved = resolve(schema);
  if (resolved.enum) return resolved.enum;
  if ('const' in resolved) return [resolved.const];
  if (resolved.items) return values(resolved.items);
  const branches = (resolved.anyOf ?? resolved.oneOf ?? []).filter(
    (branch) => branch.type !== 'null'
  );
  if (branches.length === 0) throw new Error(`no closed vocabulary in ${JSON.stringify(schema)}`);
  return branches.flatMap(values);
}

export function snapshotVocabulary(location: SnapshotLocation): unknown[] {
  return values(locate(location));
}

export function snapshotStringBounds(location: SnapshotLocation): { min: number; max: number } {
  const schema = resolve(locate(location));
  if (schema.minLength === undefined || schema.maxLength === undefined) {
    throw new Error(`no length bounds in ${JSON.stringify(schema)}`);
  }
  return { min: schema.minLength, max: schema.maxLength };
}

function unwrap(schema: z.ZodType): z.ZodType {
  if (
    schema instanceof z.ZodOptional ||
    schema instanceof z.ZodNullable ||
    schema instanceof z.ZodDefault ||
    schema instanceof z.ZodArray
  ) {
    return unwrap(schema.unwrap() as z.ZodType);
  }
  if (schema instanceof z.ZodPipe) return unwrap(schema.in as z.ZodType);
  return schema;
}

export function fieldSchema(root: z.ZodType, ...keys: string[]): z.ZodType {
  return keys.reduce<z.ZodType>((schema, key) => {
    const object = unwrap(schema);
    if (!(object instanceof z.ZodObject))
      throw new Error(`cannot read ${key} from a non-object schema`);
    const field = object.shape[key];
    if (!field) throw new Error(`no field ${key}`);
    return field as z.ZodType;
  }, root);
}

export function expectSnapshotVocabulary(schema: z.ZodType, location: SnapshotLocation): void {
  const allowed = snapshotVocabulary(location);
  const vocabulary = unwrap(schema);
  for (const value of allowed)
    expect(vocabulary.safeParse(value).success, String(value)).toBe(true);
  expect(vocabulary.safeParse(`${allowed.join('_')}_next`).success).toBe(false);
  if (!(vocabulary instanceof z.ZodEnum))
    throw new Error('the frontend vocabulary is not a closed enum');
  expect([...vocabulary.options].sort()).toEqual([...allowed].sort());
}
