import { describe, expect, it } from 'vitest';
import {
  AcceptInviteRequestSchema,
  LoginRequestSchema,
  PasswordResetRequestSchema,
} from '../auth.schema';
import { snapshotStringBounds } from './openapi-snapshot';

const password = (length: number) => 'p'.repeat(length);
const policy = snapshotStringBounds({ schema: 'UserCreateRequest', property: 'password' });

describe('login password', () => {
  const transport = snapshotStringBounds({ schema: 'LoginRequest', property: 'password' });
  const parses = (length: number) =>
    LoginRequestSchema.safeParse({ email: 'ada@example.com', password: password(length) }).success;

  it('accepts the transport bounds and refuses one past each, not the policy floor', () => {
    expect(parses(transport.min)).toBe(true);
    expect(parses(transport.max)).toBe(true);
    expect(parses(transport.min - 1)).toBe(false);
    expect(parses(transport.max + 1)).toBe(false);
    expect(parses(policy.min - 1)).toBe(true);
  });
});

describe.each([
  ['invite acceptance', AcceptInviteRequestSchema, 'AcceptInviteRequest'],
  ['password reset', PasswordResetRequestSchema, 'PasswordResetRequest'],
])('%s password', (_, schema, component) => {
  const transport = snapshotStringBounds({ schema: component, property: 'password' });
  const parses = (length: number) =>
    schema.safeParse({ token: 't', password: password(length) }).success;

  it('refuses fewer characters than the account policy and more than the transport bound', () => {
    expect(parses(policy.min)).toBe(true);
    expect(parses(transport.max)).toBe(true);
    expect(parses(policy.min - 1)).toBe(false);
    expect(parses(transport.max + 1)).toBe(false);
  });
});
