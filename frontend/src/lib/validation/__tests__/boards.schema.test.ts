import { describe, expect, it } from 'vitest';
import { TemplateBindingsSchema, TemplateReadSchema } from '../artifact-templates.schema';
import { BoardDocumentSchema, BoardItemWriteSchema, BoardReadSchema } from '../boards.schema';

const ARTIFACT = '11111111-1111-4111-8111-111111111111';
const MATERIALIZATION = '33333333-3333-4333-8333-333333333333';
const OTHER_MATERIALIZATION = '44444444-4444-4444-8444-444444444444';
const HASH = 'a'.repeat(64);

function item(overrides: Record<string, unknown> = {}) {
  return { item_key: 'comparison', artifact_id: ARTIFACT, ...overrides };
}

describe('board items', () => {
  it('defaults a placed item to the artifact head with no pin and no caption', () => {
    const parsed = BoardItemWriteSchema.parse(item());
    expect(parsed.binding).toBe('current');
    expect(parsed.pinned_materialization_id).toBeNull();
    expect(parsed.caption).toBeNull();
    expect(parsed.layout).toEqual({ column_span: 12, row_span: 1 });
    expect(parsed.citations).toEqual([]);
  });

  it('refuses a pinned item that names no materialization', () => {
    expect(BoardItemWriteSchema.safeParse(item({ binding: 'pinned' })).success).toBe(false);
  });

  it('refuses a current item that names one', () => {
    const result = BoardItemWriteSchema.safeParse(
      item({ binding: 'current', pinned_materialization_id: MATERIALIZATION })
    );
    expect(result.success).toBe(false);
  });

  it('refuses two citations of the same evidence key', () => {
    const result = BoardItemWriteSchema.safeParse(
      item({
        item_key: 'narrative',
        citations: [
          { evidence_item_key: 'comparison', materialization_id: MATERIALIZATION },
          { evidence_item_key: 'comparison', materialization_id: OTHER_MATERIALIZATION },
        ],
      })
    );
    expect(result.success).toBe(false);
  });

  it('refuses an item key the backend pattern would reject', () => {
    expect(BoardItemWriteSchema.safeParse(item({ item_key: 'Comparison' })).success).toBe(false);
    expect(BoardItemWriteSchema.safeParse(item({ item_key: '-lead' })).success).toBe(false);
  });
});

describe('board documents', () => {
  it('refuses a repeated item key, because a key identifies a position across an edit', () => {
    const result = BoardDocumentSchema.safeParse({
      title: 'Review',
      mode: 'document',
      items: [item(), item()],
    });
    expect(result.success).toBe(false);
  });

  it('refuses more items than a board may hold', () => {
    const items = Array.from({ length: 25 }, (_, index) => item({ item_key: `item-${index}` }));
    const result = BoardDocumentSchema.safeParse({ title: 'Review', mode: 'grid', items });
    expect(result.success).toBe(false);
  });

  it('accepts an empty board in either mode', () => {
    for (const mode of ['grid', 'document'] as const) {
      expect(BoardDocumentSchema.parse({ title: 'Empty', mode, items: [] }).items).toEqual([]);
    }
  });
});

describe('template bindings', () => {
  it('accepts a template definition that carries no concrete identity', () => {
    const template = TemplateReadSchema.parse({
      key: 'run-comparison:v1',
      version: 1,
      hash: HASH,
      title: 'Run comparison with interpretation',
      description: 'One chart and a narrative.',
      mode: 'document',
      slots: [{ name: 'run_ids', slot_type: 'run_ids', required: true, minimum: 2, maximum: 12 }],
      items: [
        { item_key: 'comparison', kind: 'timeseries:v1', position: 1, title: 'Chart', cites: [] },
      ],
    });
    expect(TemplateReadSchema.safeParse({ ...template, artifact_id: ARTIFACT }).success).toBe(false);
  });

  it('refuses a slot the closed binding model does not declare', () => {
    const result = TemplateBindingsSchema.safeParse({ run_ids: [ARTIFACT], sample_role: 'control' });
    expect(result.success).toBe(false);
  });

  it('refuses more runs than one series selection may name', () => {
    const runs = Array.from({ length: 13 }, () => ARTIFACT);
    expect(TemplateBindingsSchema.safeParse({ run_ids: runs }).success).toBe(false);
  });

  it('leaves every undeclared slot null rather than inventing a value', () => {
    const bindings = TemplateBindingsSchema.parse({ metric_id: ARTIFACT });
    expect(bindings.run_ids).toBeNull();
    expect(bindings.experiment_id).toBeNull();
    expect(bindings.narrative).toBeNull();
  });
});

describe('board attribution', () => {
  it('accepts a board an agent created with a delegated credential', () => {
    const parsed = BoardReadSchema.parse({
      id: ARTIFACT,
      title: 'Agent review',
      mode: 'document',
      state: 'active',
      record_revision: 1,
      item_count: 0,
      template: null,
      template_bindings: null,
      creator: {
        principal_id: MATERIALIZATION,
        principal_type: 'service',
        actor_name: 'Screening agent',
        credential_kind: 'delegated',
      },
      authorship: 'agent',
      created_at: '2026-09-05T00:00:00Z',
      archived_at: null,
    });
    expect(parsed.creator.credential_kind).toBe('delegated');
    expect(parsed.authorship).toBe('agent');
  });
});
