import { describe, expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  ArtifactSpecSchema,
  type NarrativeBlock,
  type NarrativeInline,
} from '@/lib/validation/artifacts.schema';
import { buildArtifactSpec, type MarkdownDraft, specToDraft } from '../lib/artifact-drafts';

const EVIDENCE = '65233dd0-dc78-4c75-80c9-ea700a55d59c';
const OTHER = 'ea55f98a-6f22-424d-b224-df6ed205cf3b';

/** One of every inline node the narrative AST allows, with the markup characters inside. */
const INLINE: NarrativeInline[] = [
  { type: 'text', value: 'a literal * and ` and [ and ] and \\ stay text' },
  { type: 'emphasis', strong: false, value: 'read *with* care' },
  { type: 'emphasis', strong: true, value: 'the headline' },
  { type: 'code', value: 'point_budget = **1000**' },
  { type: 'citation', materialization_id: EVIDENCE, label: 'Fig 1' },
  { type: 'citation', materialization_id: OTHER, label: null },
];

function roundTrip(blocks: NarrativeBlock[]): NarrativeBlock[] {
  const spec = ArtifactSpecSchema.parse({ kind: 'markdown:v1', title: 'Findings', blocks });
  const rebuilt = buildArtifactSpec(specToDraft(spec));
  if (!rebuilt.valid) throw new Error(rebuilt.errors.join('; '));
  if (rebuilt.spec.kind !== 'markdown:v1') throw new Error('the kind changed');
  return rebuilt.spec.blocks;
}

function parsed(blocks: NarrativeBlock[]): NarrativeBlock[] {
  const spec = ArtifactSpecSchema.parse({ kind: 'markdown:v1', title: 'Findings', blocks });
  if (spec.kind !== 'markdown:v1') throw new Error('the kind changed');
  return spec.blocks;
}

const CASES: [string, NarrativeBlock[]][] = [
  ...INLINE.map((node): [string, NarrativeBlock[]] => [
    `a paragraph of one ${node.type} node`,
    [{ type: 'paragraph', content: [node] }],
  ]),
  ...INLINE.map((node): [string, NarrativeBlock[]] => [
    `a heading of one ${node.type} node`,
    [{ type: 'heading', level: 3, content: [node] }],
  ]),
  ...INLINE.map((node): [string, NarrativeBlock[]] => [
    `a list item of one ${node.type} node`,
    [{ type: 'list', ordered: true, items: [[node]] }],
  ]),
  ['every inline node in one paragraph', [{ type: 'paragraph', content: INLINE }]],
  ['every inline node in one heading', [{ type: 'heading', level: 1, content: INLINE }]],
  [
    'every inline node in one list item, beside one item per node',
    [{ type: 'list', ordered: false, items: [INLINE, ...INLINE.map((node) => [node])] }],
  ],
  [
    'a list item whose text carries a newline',
    [{ type: 'list', ordered: false, items: [[{ type: 'text', value: 'first\nsecond' }]] }],
  ],
  [
    'every block kind together',
    [
      { type: 'heading', level: 2, content: INLINE },
      { type: 'paragraph', content: INLINE },
      { type: 'list', ordered: true, items: [INLINE] },
    ],
  ],
];

describe('a narrative loaded into the form and saved again', () => {
  it.each(CASES)('keeps %s', (_name, blocks) => {
    expect(roundTrip(blocks)).toEqual(parsed(blocks));
  });

  it('keeps the narrative the shared fixture froze', () => {
    const fixture = artifactFixture('markdown-v1') as { blocks: NarrativeBlock[] };
    expect(roundTrip(fixture.blocks)).toEqual(parsed(fixture.blocks));
  });
});

describe('citations in the narrative form', () => {
  it('numbers each cited materialization once, in order of first use', () => {
    const spec = ArtifactSpecSchema.parse({
      kind: 'markdown:v1',
      title: 'Findings',
      blocks: [
        {
          type: 'paragraph',
          content: [
            { type: 'citation', materialization_id: OTHER, label: 'a' },
            { type: 'citation', materialization_id: EVIDENCE, label: null },
            { type: 'citation', materialization_id: OTHER, label: 'b' },
          ],
        },
      ],
    });

    expect(specToDraft(spec)).toMatchObject({
      blocks: [{ type: 'paragraph', text: '[a](cite:1)[](cite:2)[b](cite:1)' }],
      citations: [
        { materializationId: OTHER, title: null },
        { materializationId: EVIDENCE, title: null },
      ],
    });
  });

  it('keeps a citation number with no cited evidence behind it as text', () => {
    const draft: MarkdownDraft = {
      kind: 'markdown:v1',
      title: 'Findings',
      blocks: [{ id: 'block', type: 'paragraph', text: 'see [x](cite:1) and [y](cite:2)' }],
      citations: [{ materializationId: EVIDENCE, title: 'Growth curve' }],
    };

    expect(buildArtifactSpec(draft)).toMatchObject({
      valid: true,
      spec: {
        blocks: [
          {
            type: 'paragraph',
            content: [
              { type: 'text', value: 'see ' },
              { type: 'citation', materialization_id: EVIDENCE, label: 'x' },
              { type: 'text', value: ' and [y](cite:2)' },
            ],
          },
        ],
      },
    });
  });
});
