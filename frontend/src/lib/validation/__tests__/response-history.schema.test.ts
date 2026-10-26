import { describe, expect, it } from 'vitest';
import { RefreshRequestSchema } from '../response-history.schema';

const RUN_ID = 'aaaaaaaa-1111-4222-8333-444444444444';
const VERSION_ID = 'bbbbbbbb-1111-4222-8333-444444444444';

describe('RefreshRequestSchema', () => {
  it('accepts a refresh that retries failed jobs', () => {
    const request = { run_ids: [RUN_ID], spec_version_ids: [VERSION_ID], retry_failed: true };
    expect(RefreshRequestSchema.parse(request)).toEqual(request);
  });

  it('reports a repeated run once', () => {
    const result = RefreshRequestSchema.safeParse({
      run_ids: [RUN_ID, RUN_ID],
      spec_version_ids: [VERSION_ID],
    });
    expect(result.success).toBe(false);
    expect(result.error?.issues.map(({ path, message }) => ({ path, message }))).toEqual([
      { path: ['run_ids'], message: 'Choose each run once.' },
    ]);
  });

  it('rejects an unknown field', () => {
    expect(
      RefreshRequestSchema.safeParse({
        run_ids: [RUN_ID],
        spec_version_ids: [VERSION_ID],
        force: true,
      }).success
    ).toBe(false);
  });
});
