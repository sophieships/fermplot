import { describe, expect, it } from 'vitest';
import { requestPollInterval } from '../hooks/use-artifacts';
import { requestRead } from './artifact-test-fixtures';

describe('durable preparation polling', () => {
  it('polls while a request is still open', () => {
    expect(requestPollInterval('success', [requestRead({ state: 'queued' })])).toBe(4000);
    expect(requestPollInterval('success', [requestRead({ state: 'running' })])).toBe(4000);
  });

  it('stops once every request has finished', () => {
    expect(requestPollInterval('success', [requestRead({ state: 'succeeded' })])).toBe(false);
    expect(requestPollInterval('success', [])).toBe(false);
  });

  it('stops asking a route that has started refusing', () => {
    expect(requestPollInterval('error', [requestRead({ state: 'running' })])).toBe(false);
    expect(requestPollInterval('pending', undefined)).toBe(false);
  });
});
