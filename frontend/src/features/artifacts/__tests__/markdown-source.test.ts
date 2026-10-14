import { describe, expect, it } from 'vitest';
import type { NarrativeBlock } from '@/lib/validation/artifacts.schema';
import {
  type CitedEvidence,
  markdownDraftBlocks,
  narrativeBlocks,
  narrativeTitle,
} from '../lib/artifact-drafts';

const EVIDENCE = '65233dd0-dc78-4c75-80c9-ea700a55d59c';
const CITED: CitedEvidence[] = [{ materializationId: EVIDENCE, title: 'Titer' }];

function read(source: string): NarrativeBlock[] {
  return narrativeBlocks(markdownDraftBlocks(source), CITED);
}

const text = (value: string) => ({ type: 'text' as const, value });

describe('Markdown source read as narrative blocks', () => {
  it('reads headings one to four, paragraphs and both list kinds', () => {
    expect(
      read(
        '# Run 12\n#### Feed\nThe feed **started** late\nand ran long.\n\n- pH drift\n* `OD600` low\n\n1. Check probe\n2) Recalibrate'
      )
    ).toEqual([
      { type: 'heading', level: 1, content: [text('Run 12')] },
      { type: 'heading', level: 4, content: [text('Feed')] },
      {
        type: 'paragraph',
        content: [
          text('The feed '),
          { type: 'emphasis', strong: true, value: 'started' },
          text(' late\nand ran long.'),
        ],
      },
      {
        type: 'list',
        ordered: false,
        items: [[text('pH drift')], [{ type: 'code', value: 'OD600' }, text(' low')]],
      },
      {
        type: 'list',
        ordered: true,
        items: [[text('Check probe')], [text('Recalibrate')]],
      },
    ]);
  });

  it('keeps a fifth heading level, a bare hash and line-start emphasis as paragraph text', () => {
    expect(read('##### Deep\n\n#\n\n*all* runs')).toEqual([
      { type: 'paragraph', content: [text('##### Deep')] },
      { type: 'paragraph', content: [text('#')] },
      {
        type: 'paragraph',
        content: [{ type: 'emphasis', strong: false, value: 'all' }, text(' runs')],
      },
    ]);
  });

  it('reads headings and list items indented up to three spaces, and drops closing hashes', () => {
    expect(read('   ## Results ##\n\n  - one\n 2. two')).toEqual([
      { type: 'heading', level: 2, content: [text('Results')] },
      { type: 'list', ordered: false, items: [[text('one')]] },
      { type: 'list', ordered: true, items: [[text('two')]] },
    ]);
  });

  it('continues a list item with a plain line and splits lists at a blank line', () => {
    expect(read('- first\n  wrapped\n- second\n\n- apart')).toEqual([
      {
        type: 'list',
        ordered: false,
        items: [[text('first wrapped')], [text('second')]],
      },
      { type: 'list', ordered: false, items: [[text('apart')]] },
    ]);
  });

  it('starts a new list when the list kind changes and ends a paragraph at a list line', () => {
    expect(read('Steps:\n- a\n1. b')).toEqual([
      { type: 'paragraph', content: [text('Steps:')] },
      { type: 'list', ordered: false, items: [[text('a')]] },
      { type: 'list', ordered: true, items: [[text('b')]] },
    ]);
  });

  it('reads a citation by its position among the cited evidence', () => {
    expect(read('Higher [](cite:1) than [x](cite:2).')).toEqual([
      {
        type: 'paragraph',
        content: [
          text('Higher '),
          { type: 'citation', materialization_id: EVIDENCE, label: null },
          text(' than [x](cite:2).'),
        ],
      },
    ]);
  });

  it('reads blank or whitespace-only source as no blocks', () => {
    expect(read('  \n\n\t\n')).toEqual([]);
  });
});

describe('the title of text written without one', () => {
  it('is the first heading, wherever it sits', () => {
    expect(narrativeTitle(read('Intro line.\n\n## Results [](cite:1)'))).toBe('Results');
  });

  it('is the opening words, shortened to 80 characters', () => {
    const long = `${'word '.repeat(30)}end`;
    expect(narrativeTitle(read(long))).toBe(
      'word word word word word word word word word word word word word word word word…'
    );
  });

  it('shortens between characters, never inside an emoji', () => {
    expect(narrativeTitle(read(`${'a'.repeat(78)}😀tail`))).toBe(`${'a'.repeat(78)}😀…`);
  });

  it('is the first list item of a narrative that opens with a list', () => {
    expect(narrativeTitle(read('- *Feed* changed\n- pH'))).toBe('Feed changed');
  });
});
