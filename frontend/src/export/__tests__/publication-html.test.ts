import { describe, expect, it } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import { manifestFixture as uiManifestFixture } from '@/features/reports/__tests__/report-test-fixtures';
import {
  escapeHtml,
  formulaSafe,
  PUBLICATION_PROFILE,
  renderPublicationHtml,
} from '../publication-html';
import { z } from 'zod';
import { PublicationManifestSchema as UiPublicationManifestSchema } from '@/lib/validation/reports.schema';
import { ExportPublicationManifestSchema as PublicationManifestSchema } from '../publication-html';
type PublicationManifest = z.infer<typeof PublicationManifestSchema>;

function manifestFixture(name: string): PublicationManifest {
  return PublicationManifestSchema.parse(uiManifestFixture(name));
}

function numericCells(html: string, itemKey: string): number[] {
  const section = html.split(`data-item-key="${itemKey}"`)[1]?.split('</section>')[0] ?? '';
  return [...section.matchAll(/<td class="numeric" data-value="([^"]+)"/g)].map((match) =>
    Number(match[1])
  );
}

describe('publication manifest mirror', () => {
  it('validates the shared fixture and expanded document and refuses an unknown field', () => {
    expect(manifestFixture('four-kinds').items).toHaveLength(4);
    expect(manifestFixture('twenty-four-items').items).toHaveLength(24);
    const loose = { ...manifestFixture('four-kinds'), current_head: true };
    expect(PublicationManifestSchema.safeParse(loose).success).toBe(false);
  });

  it('keeps unsupported payload provenance readable only in the UI', () => {
    const manifest = manifestFixture('four-kinds');
    const item = manifest.items[0];
    const document = { ...manifest, items: [{ ...item, payload: { kind: item.kind } }] };
    expect(UiPublicationManifestSchema.parse(document).items[0].materialization_id).toBe(
      item.materialization_id
    );
    expect(PublicationManifestSchema.safeParse(document).success).toBe(false);
  });

  it('requires matching payload kinds and contiguous export ordering', () => {
    const manifest = manifestFixture('four-kinds');
    for (const patch of [{ kind: 'markdown:v1' }, { position: 1 }]) {
      const document = {
        ...manifest,
        items: [{ ...manifest.items[0], ...patch }, ...manifest.items.slice(1)],
      };
      expect(UiPublicationManifestSchema.safeParse(document).success).toBe(true);
      expect(PublicationManifestSchema.safeParse(document).success).toBe(false);
    }
  });

  it('uses the shared revision validation for export evidence', () => {
    const manifest = manifestFixture('four-kinds');
    const document = { ...manifest, evidence: { ...manifest.evidence, catalogue_epoch: 'bad' } };
    expect(UiPublicationManifestSchema.safeParse(document).success).toBe(false);
    expect(PublicationManifestSchema.safeParse(document).success).toBe(false);
  });

  it.each([
    'narrative-only',
    'repeated-materialization',
  ])('accepts and renders the shared %s fixture', (name) => {
    const manifest = manifestFixture(name);
    const rendered = renderPublicationHtml(manifest);
    for (const item of manifest.items)
      expect(rendered.html).toContain(`data-item-key="${item.item_key}"`);
    if (name === 'narrative-only') expect(manifest.evidence.runs).toEqual([]);
    else expect(manifest.items[0].materialization_id).toBe(manifest.items[1].materialization_id);
  });

  it('accepts the publication API additions without dropping its frozen payloads', () => {
    const fixture = manifestFixture('four-kinds');
    const document = {
      ...fixture,
      mode: 'document',
      counts: { ...fixture.counts, warnings: 4 },
      items: fixture.items.map((item) => ({
        ...item,
        input_manifest_id: fixture.publication_id,
        author: { ...fixture.publisher, credential_kind: 'delegated' },
        authorship: 'human',
        citations: [],
        coverage: null,
        warnings: [
          {
            code: 'reviewed_warning',
            message: 'Reviewed source warning',
            item_key: item.item_key,
            detail: { source: 'retained' },
          },
        ],
      })),
    };
    const manifest = PublicationManifestSchema.parse(document);
    expect(manifest.mode).toBe('document');
    expect(manifest.items[0].author?.credential_kind).toBe('delegated');
    expect(manifest.items[0].warnings[0].detail).toEqual({ source: 'retained' });
    expect(renderPublicationHtml(manifest).chartCount).toBe(1);
  });
});

describe('static publication HTML', () => {
  const manifest = manifestFixture('four-kinds');
  const rendered = renderPublicationHtml(manifest);

  it('renders every item and one SVG chart per panel', () => {
    expect(rendered.chartCount).toBe(manifest.counts.chart_panels);
    for (const item of manifest.items)
      expect(rendered.html).toContain(`data-item-key="${item.item_key}"`);
    const svgs = rendered.html.match(/<svg /g) ?? [];
    expect(svgs).toHaveLength(manifest.counts.chart_panels);
    expect(rendered.html).toContain(
      `width="${PUBLICATION_PROFILE.chartWidth}" height="${PUBLICATION_PROFILE.chartHeight}"`
    );
    expect(rendered.html).toContain('@page { size: A4 portrait; margin: 18mm; }');
    expect(rendered.html).toContain('animation: none !important');
    expect(rendered.html).toContain('thead { display: table-header-group; }');
  });

  it('states where each item and citation was captured from', () => {
    expect(rendered.html).toContain(
      '<p class="provenance">Captured 2026-09-06T11:00:00Z from artifact 399c9397-754e-5b0d-8b4d-29cff8ec7370, version 9adf1f41-b32d-546c-b34c-7c2170291e87.</p>'
    );
    expect(rendered.html).toContain(
      '<li><cite>[Fig 1]</cite> artifact ea55f98a-6f22-424d-b224-df6ed205cf3b, version 6193f494-a1d5-4237-8812-48aaee245ca7</li>'
    );
  });

  it('carries the stored numbers of the retained-point table exactly', () => {
    const payload = artifactFixture('timeseries-v1') as {
      series: { times: number[]; values: number[] }[];
    };
    const stored = payload.series.flatMap((series) =>
      series.times.flatMap((time, index) => [time, series.values[index]])
    );
    expect(numericCells(rendered.html, 'timeseries-v1-1')).toEqual(stored);
  });

  it('plots the API retained points at the profile axis coordinates', () => {
    const payload = artifactFixture('timeseries-v1') as {
      series: { times: number[]; values: number[] }[];
    };
    const svg = rendered.html.match(/<svg [\s\S]*?<\/svg>/)?.[0] ?? '';
    const paths = [...svg.matchAll(/<path d="([^"]+)"[^>]+stroke-width="1.5"/g)];
    expect(paths).toHaveLength(2);
    // The plot spans y 32–284 px of the 320 px canvas, and values up to 10 get a 0–15 axis.
    paths.forEach((path, seriesIndex) => {
      const points = [...path[1].matchAll(/[ML]([\d.]+) ([\d.]+)/g)];
      expect(points).toHaveLength(3);
      points.forEach((point, index) => {
        expect(Number(point[1])).toBeCloseTo(44 + payload.series[seriesIndex].times[index] * 486);
        expect(Number(point[2])).toBeCloseTo(
          284 - payload.series[seriesIndex].values[index] * 16.8
        );
      });
    });
    expect(svg).not.toContain('font-family:"');
  });

  it('labels fractional elapsed ticks without rounding them to adjacent integers', () => {
    const svg = rendered.html.match(/<svg [\s\S]*?<\/svg>/)?.[0] ?? '';
    const labels = [...svg.matchAll(/<text[^>]*>([^<]+)<\/text>/g)].map((match) => match[1]);
    expect(labels).toContain('0.5');
    expect(labels).toContain('1.5');
  });

  it('carries the KPI value and every contributor scalar exactly', () => {
    const payload = artifactFixture('kpi-v1') as {
      value: number;
      contributors: { value: number }[];
    };
    expect(rendered.html).toContain(`<span class="kpi-value" data-value="${payload.value}">`);
    expect(numericCells(rendered.html, 'kpi-v1-1')).toEqual(
      payload.contributors.map((contributor) => contributor.value)
    );
  });

  it('carries every prepared matrix scalar exactly', () => {
    const payload = artifactFixture('response-table-v1') as {
      matrix: {
        responses: { id: string }[];
        rows: {
          cells: { response_id: string; scalar: { outcome: string; value?: number } | null }[];
        }[];
      };
    };
    const stored = payload.matrix.rows.flatMap((row) =>
      payload.matrix.responses.flatMap((response) => {
        const cell = row.cells.find((entry) => entry.response_id === response.id);
        return cell?.scalar?.outcome === 'value' ? [cell.scalar.value as number] : [];
      })
    );
    expect(stored.length).toBeGreaterThan(0);
    expect(numericCells(rendered.html, 'response-table-v1-1')).toEqual(stored);
  });

  it('embeds nothing that loads or executes', () => {
    expect(rendered.html).not.toMatch(/<script|<img|<link|<iframe|<object|<embed|<a /i);
    expect(rendered.html).not.toMatch(/\s(src|href|on\w+)=/i);
    expect(rendered.html).not.toMatch(/url\((?!["']?#)/i);
    expect(rendered.html).not.toMatch(/javascript:/i);
  });

  it('renders the twenty-four item document completely', () => {
    const large = manifestFixture('twenty-four-items');
    const document = renderPublicationHtml(large);
    expect(document.chartCount).toBe(6);
    expect(document.html.match(/<section class="item/g)).toHaveLength(24);
  });
});

describe('hostile narrative and labels', () => {
  const manifest = manifestFixture('four-kinds');

  function withMarkdownText(value: string): PublicationManifest {
    const items = manifest.items.map((item) => {
      if (item.kind !== 'markdown:v1' || item.payload.kind !== 'markdown:v1') return item;
      return {
        ...item,
        title: value,
        payload: {
          ...item.payload,
          blocks: [{ type: 'paragraph' as const, content: [{ type: 'text' as const, value }] }],
        },
      };
    });
    return { ...manifest, items };
  }

  it('escapes script and markup in narrative text and titles', () => {
    const hostile = '<script>alert(1)</script><img src=x onerror=alert(2)> & "quotes"';
    const html = renderPublicationHtml(withMarkdownText(hostile)).html;
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;script&gt;alert(1)&lt;/script&gt;');
    expect(html).toContain('&amp; &quot;quotes&quot;');
  });

  it('keeps a remote URL as inert text, never as a reference', () => {
    const html = renderPublicationHtml(
      withMarkdownText('see https://example.test/a.png and javascript:alert(1)')
    ).html;
    expect(html).toContain('see https://example.test/a.png');
    expect(html).not.toMatch(/\s(src|href)=/i);
  });

  it('prefixes formula-leading text and leaves numbers alone', () => {
    expect(formulaSafe('=SUM(A1:A9)')).toBe("'=SUM(A1:A9)");
    expect(formulaSafe('  @cmd')).toBe("'  @cmd");
    expect(formulaSafe('\t-5')).toBe("'\t-5");
    expect(formulaSafe('-1.5e3')).toBe('-1.5e3');
    expect(formulaSafe('+42')).toBe('+42');
    expect(formulaSafe('-inf')).toBe("'-inf");
    expect(formulaSafe('plain text')).toBe('plain text');
    const html = renderPublicationHtml(withMarkdownText('=HYPERLINK("x")')).html;
    expect(html).toContain('&#39;=HYPERLINK(&quot;x&quot;)');
  });

  it('wraps a very long label without truncating it', () => {
    const long = 'L'.repeat(190);
    const html = renderPublicationHtml(withMarkdownText(long)).html;
    expect(html).toContain(long);
    expect(html).toContain('overflow-wrap: anywhere');
  });

  it('numbers a citation that has no label', () => {
    const items = manifest.items.map((item) => {
      if (item.payload.kind !== 'markdown:v1') return item;
      const citations = item.payload.citations.map((citation) => ({ ...citation, label: null }));
      const cite = {
        type: 'citation' as const,
        label: null,
        materialization_id: citations[0].materialization_id,
      };
      const blocks = [{ type: 'paragraph' as const, content: [cite] }];
      return { ...item, payload: { ...item.payload, citations, blocks } };
    });
    const html = renderPublicationHtml({ ...manifest, items }).html;
    expect(html).toContain(
      '<p><cite data-materialization="65233dd0-dc78-4c75-80c9-ea700a55d59c">[1]</cite></p>'
    );
    expect(html).toContain(
      '<li><cite>[1]</cite> artifact ea55f98a-6f22-424d-b224-df6ed205cf3b, version 6193f494-a1d5-4237-8812-48aaee245ca7</li>'
    );
  });

  it('escapes every HTML special character', () => {
    expect(escapeHtml(`<>&"'`)).toBe('&lt;&gt;&amp;&quot;&#39;');
  });
});


it('refuses a fixture captured under an unknown payload build', () => {
  const manifest = manifestFixture('four-kinds');
  manifest.items[0].captured_renderer_build = 'unknown-build';
  expect(() => renderPublicationHtml(manifest)).toThrow(
    'This evidence was saved by another version of fermPlot and cannot be displayed here.'
  );
});
