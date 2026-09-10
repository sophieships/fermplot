import { describe, expect, it } from 'vitest';
import { z } from 'zod';
import { problemCode, problemDetail } from '../problem';

describe('problem envelopes', () => {
  it('reads string codes without coercing malformed JSON details', () => {
    expect(problemCode({ detail: { code: 'command_busy', extra: true } })).toBe('command_busy');
    expect(problemCode({ detail: { code: '' } })).toBe('');
    for (const body of [
      null,
      [],
      'command_busy',
      {},
      { detail: 'command_busy' },
      { detail: ['command_busy'] },
      { detail: { code: 409 } },
      { detail: { code: ['command_busy'] } },
    ]) {
      expect(problemCode(body)).toBeNull();
    }
  });

  it('keeps the supplied schema’s bounds and unknown-field policy', () => {
    const schema = z.object({
      code: z.string(),
      limit: z.number().int().nonnegative().optional(),
    });
    const body = { detail: { code: 'refused', limit: 4, extra: 'retained' } };
    expect(problemDetail(body, schema)).toEqual({ code: 'refused', limit: 4 });
    expect(problemDetail(body, schema.passthrough())).toEqual(body.detail);
    expect(problemDetail(body, schema.strict())).toBeNull();
    for (const limit of [-1, 1.5, '4', null]) {
      expect(problemDetail({ detail: { code: 'refused', limit } }, schema)).toBeNull();
    }
  });

  it('accepts a string detail only when the caller’s schema permits it', () => {
    const schema = z.union([z.string(), z.object({ code: z.string() })]);
    expect(problemDetail({ detail: '' }, schema)).toBe('');
    expect(problemDetail({ detail: 'Invalid session token' }, schema)).toBe(
      'Invalid session token'
    );
    expect(problemDetail({ detail: { code: 'credential_revoked' } }, schema)).toEqual({
      code: 'credential_revoked',
    });
    expect(problemDetail({ detail: ['Invalid session token'] }, schema)).toBeNull();
  });
});
