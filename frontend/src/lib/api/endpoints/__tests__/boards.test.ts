// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { BoardDocument } from '@/lib/validation/boards.schema';
import { UnsentRequestError } from '../../errors';
import { boardsAPI } from '../boards';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const BOARD_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const ARTIFACT_ID = 'ea55f98a-6f22-424d-b224-df6ed205cf3b';

function item(key: string) {
  return {
    item_key: key,
    artifact_id: ARTIFACT_ID,
    binding: 'current' as const,
    pinned_materialization_id: null,
    caption: null,
    layout: { width: 'full', page_break_before: false },
    detached: false,
    citations: [],
  };
}

beforeEach(() => vi.mocked(fetch).mockReset());

describe('a board document the schema refuses', () => {
  it('is never sent, so no idempotency key is spent on it', async () => {
    const document = {
      title: 'Weekly review',
      items: Array.from({ length: 25 }, (_unused, index) => item(`chart-${index}`)),
    } as BoardDocument;

    await expect(
      boardsAPI.update(BOARD_ID, document, 'ui-key', `"board:${BOARD_ID}:4"`)
    ).rejects.toBeInstanceOf(UnsentRequestError);
    expect(fetch).not.toHaveBeenCalled();
  });
});
