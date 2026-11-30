import { expect, test } from '@playwright/test';
import { deniesFraming } from './frame-ancestors';

test('frame-ancestors uses the first occurrence', () => {
  expect(deniesFraming("frame-ancestors 'self'; frame-ancestors 'none'")).toBe(false);
});

test('frame-ancestors denies framing alongside other directives', () => {
  expect(deniesFraming("default-src 'self'; frame-ancestors 'none'; script-src 'self'")).toBe(true);
});
