import { describe, expect, it } from 'vitest';
import { escapeHtml } from '../escape-html';

describe('escapeHtml', () => {
  it('escapes the five HTML special characters', () => {
    expect(escapeHtml(`<a href="x" title='y'>Tom & Jerry</a>`)).toBe(
      '&lt;a href=&quot;x&quot; title=&#39;y&#39;&gt;Tom &amp; Jerry&lt;/a&gt;'
    );
  });

  it('escapes an already escaped entity again', () => {
    expect(escapeHtml('&amp; &lt;')).toBe('&amp;amp; &amp;lt;');
  });

  it('returns an empty string unchanged', () => {
    expect(escapeHtml('')).toBe('');
  });

  it('leaves non-ASCII text unchanged', () => {
    expect(escapeHtml('Glucose µg/mL — 37 °C, 酵母 🧫')).toBe('Glucose µg/mL — 37 °C, 酵母 🧫');
  });
});
