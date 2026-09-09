import { z } from 'zod';
import { LineChart, ScatterChart } from 'echarts/charts';
import {
  DataZoomComponent,
  GridComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from 'echarts/components';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import type { ChartTheme } from '@/lib/chart-theme';
import { formatMeasurementValue } from '@/lib/format-measurement';
import { artifactChartOption } from '@/lib/render/artifact-chart-option';
import type {
  ArtifactRendering,
  RenderChart,
  RenderKpi,
  RenderNarrative,
  RenderNotice,
  RenderOptions,
  RenderStatus,
  RenderTable,
} from '@/lib/render/artifact-rendering';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import {
  ArtifactPayloadSchema,
  type NarrativeBlock,
  type NarrativeInline,
} from '@/lib/validation/artifacts.schema';
import {
  PublicationManifestSchema,
  PUBLICATION_RENDER_OPTIONS,
  PUBLICATION_ITEM_MAX,
} from '@/lib/validation/reports.schema';

const ExportPublicationItemSchema = PublicationManifestSchema.shape.items.element
  .extend({ payload: ArtifactPayloadSchema })
  .refine((item) => item.payload.kind === item.kind, {
    message: "An item's payload must be of the item's kind",
  });

export const ExportPublicationManifestSchema = PublicationManifestSchema.extend({
  items: z.array(ExportPublicationItemSchema).min(1).max(PUBLICATION_ITEM_MAX),
}).refine((manifest) => manifest.items.every((item, index) => item.position === index), {
  message: 'Items must be ordered by position from zero without gaps',
});

type PublicationManifest = z.infer<typeof ExportPublicationManifestSchema>;
type PublicationItem = z.infer<typeof ExportPublicationItemSchema>;

echarts.use([
  TooltipComponent,
  GridComponent,
  DataZoomComponent,
  MarkLineComponent,
  MarkAreaComponent,
  LineChart,
  ScatterChart,
  SVGRenderer,
]);

/** Everything `publication-v1` pins; the PDF stage reads the page geometry from here too. */
export const PUBLICATION_PROFILE = {
  name: PUBLICATION_RENDER_OPTIONS.profile,
  chartWidth: PUBLICATION_RENDER_OPTIONS.width,
  chartHeight: PUBLICATION_RENDER_OPTIONS.height,
  locale: PUBLICATION_RENDER_OPTIONS.locale,
  timeZone: PUBLICATION_RENDER_OPTIONS.timeZone,
  pageSize: 'A4 portrait',
  pageMarginMm: 18,
  deviceScaleFactor: 1,
  fontFamily: '"DejaVu Sans", sans-serif',
  monoFontFamily: '"DejaVu Sans Mono", monospace',
} as const;

// Literal colours, not the `globals.css` tokens the UI reads (chart-rules rule 5): the
// exporter has no stylesheet, and a deterministic profile cannot depend on one.
export const PUBLICATION_CHART_THEME: ChartTheme = {
  series: ['#1d4ed8', '#15803d', '#be185d', '#a16207', '#7e22ce', '#0f766e', '#1e3a8a', '#9f1239'],
  axis: '#4b5563',
  grid: '#e5e7eb',
  event: '#d97706',
  foreground: '#111827',
  card: '#ffffff',
  mutedForeground: '#6b7280',
  border: '#d1d5db',
  primary: '#0f766e',
  primaryForeground: '#ffffff',
  mono: 'DejaVu Sans Mono, monospace',
};

const RENDER_OPTIONS: RenderOptions = {
  ...PUBLICATION_RENDER_OPTIONS,
  theme: PUBLICATION_CHART_THEME,
};

// Mirrors backend/app/services/csv_safety.py: TAB and CR trigger because a reader that
// trims them evaluates what follows; a plain number is never prefixed.
const FORMULA_TRIGGERS = new Set(['=', '+', '-', '@', '\t', '\r']);
const PLAIN_NUMBER = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

export function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/** Prefix text a spreadsheet would evaluate, so a copied table cannot run a formula. */
export function formulaSafe(text: string): string {
  const probe = text.replace(/^ +/, '');
  if (FORMULA_TRIGGERS.has(probe[0] ?? '') && !PLAIN_NUMBER.test(probe.trimEnd())) {
    return `'${text}`;
  }
  return text;
}

function text(value: string): string {
  return escapeHtml(formulaSafe(value));
}

export interface PublicationHtml {
  html: string;
  echartsVersion: string;
  chartCount: number;
}

export function chartSvg(chart: RenderChart): string {
  const instance = echarts.init(null, null, {
    renderer: 'svg',
    ssr: true,
    width: PUBLICATION_PROFILE.chartWidth,
    height: PUBLICATION_PROFILE.chartHeight,
  });
  try {
    instance.setOption({ ...artifactChartOption(chart, RENDER_OPTIONS), animation: false });
    if (chart.xMode === 'relative') {
      instance.setOption({ xAxis: { axisLabel: { formatter: formatMeasurementValue } } });
    }
    return instance.renderToSVGString();
  } finally {
    instance.dispose();
  }
}

function statusHtml(status: RenderStatus | null): string {
  if (status === null) return '';
  const detail = status.detail === null ? '' : ` <small>${text(status.detail)}</small>`;
  return `<span class="status tone-${status.tone}"><span class="glyph">${escapeHtml(status.glyph)}</span> ${text(status.label)}${detail}</span>`;
}

function tableHtml(table: RenderTable): string {
  const head = table.columns
    .map((column) => {
      const unit = column.unit === null ? '' : ` <small>(${text(column.unit)})</small>`;
      return `<th scope="col"${column.numeric ? ' class="numeric"' : ''}>${text(column.label)}${unit}</th>`;
    })
    .join('');
  const body = table.rows
    .map((row) => {
      const cells = row.cells
        .map((cell, index) => {
          const numeric = table.columns[index]?.numeric && cell.value !== null;
          const detail = cell.detail === null ? '' : `<br><small>${text(cell.detail)}</small>`;
          if (numeric) {
            return `<td class="numeric" data-value="${String(cell.value)}">${escapeHtml(cell.text)}${detail}${statusHtml(cell.status)}</td>`;
          }
          return `<td>${text(cell.text)}${detail}${statusHtml(cell.status)}</td>`;
        })
        .join('');
      return `<tr>${cells}</tr>`;
    })
    .join('');
  return `<table class="evidence-table"><caption>${text(table.caption)}</caption><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

function factsHtml(rendering: ArtifactRendering): string {
  const facts = rendering.facts
    .map((fact) => `<dt>${text(fact.label)}</dt><dd>${text(fact.value)}</dd>`)
    .join('');
  return `<dl class="facts">${facts}</dl>`;
}

function noticesHtml(notices: readonly RenderNotice[]): string {
  if (notices.length === 0) return '';
  const items = notices
    .map(
      (notice) =>
        `<li class="tone-${notice.status.tone}" data-code="${escapeHtml(notice.code)}">${statusHtml(notice.status)} ${text(notice.message)}</li>`
    )
    .join('');
  return `<ul class="notices">${items}</ul>`;
}

function kpiHtml(kpi: RenderKpi): string {
  const value =
    kpi.value === null
      ? `<span class="kpi-value">${text(kpi.text)}</span>`
      : `<span class="kpi-value" data-value="${String(kpi.value)}">${escapeHtml(kpi.text)}</span>`;
  return `<p class="kpi">${value} <span class="kpi-scope">${text(kpi.statistic)} · ${text(kpi.scope)}</span> ${statusHtml(kpi.status)}</p>`;
}

function inlineHtml(nodes: readonly NarrativeInline[]): string {
  return nodes
    .map((node) => {
      if (node.type === 'text') return text(node.value);
      if (node.type === 'emphasis') {
        const tag = node.strong ? 'strong' : 'em';
        return `<${tag}>${text(node.value)}</${tag}>`;
      }
      if (node.type === 'code') return `<code>${escapeHtml(node.value)}</code>`;
      const label = node.label ?? node.materialization_id.slice(0, 8);
      return `<cite data-materialization="${escapeHtml(node.materialization_id)}">[${text(label)}]</cite>`;
    })
    .join('');
}

function blockHtml(block: NarrativeBlock): string {
  if (block.type === 'heading') {
    const level = Math.min(block.level + 2, 6);
    return `<h${level}>${inlineHtml(block.content)}</h${level}>`;
  }
  if (block.type === 'paragraph') return `<p>${inlineHtml(block.content)}</p>`;
  const tag = block.ordered ? 'ol' : 'ul';
  const items = block.items.map((item) => `<li>${inlineHtml(item)}</li>`).join('');
  return `<${tag}>${items}</${tag}>`;
}

function narrativeHtml(narrative: RenderNarrative): string {
  const citations = narrative.citations
    .map(
      (citation) =>
        `<li><cite>[${text(citation.label ?? citation.materialization_id.slice(0, 8))}]</cite> materialization ${escapeHtml(citation.materialization_id)}, payload sha256 ${escapeHtml(citation.payload_hash)}</li>`
    )
    .join('');
  const list = citations === '' ? '' : `<ul class="citations">${citations}</ul>`;
  return `<div class="narrative">${narrative.blocks.map(blockHtml).join('')}${list}</div>`;
}

function chartFigure(chart: RenderChart): string {
  const unit = chart.unit === null ? '' : ` (${text(chart.unit)})`;
  const anchor = chart.anchorEventType === null ? '' : `, anchored to ${text(chart.anchorEventType)}`;
  return `<figure class="chart" data-chart-key="${escapeHtml(chart.key)}">${chartSvg(chart)}<figcaption>${text(chart.metricName)}${unit}, ${text(chart.frame)}${anchor}; ${chart.series.length} series</figcaption></figure>`;
}

function pinsHtml(item: PublicationItem): string {
  return `<dl class="pins"><dt>Artifact</dt><dd>${escapeHtml(item.artifact_id)}</dd><dt>Version</dt><dd>${escapeHtml(item.version_id)}</dd><dt>Materialization</dt><dd>${escapeHtml(item.materialization_id)}</dd><dt>Payload sha256</dt><dd>${escapeHtml(item.payload_hash)}</dd><dt>Captured</dt><dd>${escapeHtml(item.captured_at)} under ${text(item.captured_renderer_profile)} ${text(item.captured_renderer_build)}</dd></dl>`;
}

function itemWarnings(item: PublicationItem): string {
  if (item.warnings.length === 0) return '';
  const list = item.warnings
    .map((warning) => `<li data-code="${escapeHtml(warning.code)}">${text(warning.message)}</li>`)
    .join('');
  return `<ul class="warnings">${list}</ul>`;
}

function itemHtml(item: PublicationItem): { html: string; charts: number } {
  const result = renderStoredPayload(item.payload, item.title, RENDER_OPTIONS, {
    build: item.captured_renderer_build,
    profile: item.captured_renderer_profile,
  });
  if (!result.supported) throw new Error(result.reason);
  const rendering = result.rendering;
  const caption = item.caption === null ? '' : `<p class="caption">${text(item.caption)}</p>`;
  const breakBefore = item.layout.page_break_before ? ' break-before' : '';
  const parts = [
    `<section class="item width-${item.layout.width}${breakBefore}" data-item-key="${escapeHtml(item.item_key)}" data-kind="${escapeHtml(item.kind)}">`,
    `<h2>${item.position + 1}. ${text(item.title)}</h2>`,
    caption,
    rendering.kpi === null ? '' : kpiHtml(rendering.kpi),
    rendering.charts.map(chartFigure).join(''),
    rendering.narrative === null ? '' : narrativeHtml(rendering.narrative),
    rendering.tables.map(tableHtml).join(''),
    noticesHtml(rendering.notices),
    itemWarnings(item),
    factsHtml(rendering),
    pinsHtml(item),
    '</section>',
  ];
  return { html: parts.join(''), charts: rendering.charts.length };
}

function attribution(who: PublicationManifest['publisher']): string {
  return `${text(who.actor_name)} (${text(who.principal_type)} ${escapeHtml(who.principal_id)}, ${text(who.credential_kind)})`;
}

function lineageHtml(manifest: PublicationManifest): string {
  const evidence = manifest.evidence;
  const runs = evidence.runs
    .map((run) => `<tr><td>${escapeHtml(run.run_id)}</td><td class="numeric">${escapeHtml(run.data_revision)}</td></tr>`)
    .join('');
  const experiments = evidence.experiments
    .map((pin) => `<li>${escapeHtml(pin.experiment_id)} at context revision ${escapeHtml(pin.context_revision)}</li>`)
    .join('');
  const specs = evidence.specs
    .map((pin) => `<li>Response ${escapeHtml(pin.response_id)}, spec version ${escapeHtml(pin.spec_version_id)} (${text(pin.method)}, digest ${escapeHtml(pin.spec_digest)})</li>`)
    .join('');
  const sources = evidence.sources
    .map((pin) => `<li>Source ${escapeHtml(pin.data_source_id)}, sha256 ${escapeHtml(pin.source_sha256)}</li>`)
    .join('');
  const conditions = evidence.conditions
    .map(
      (pin) =>
        `<li>Run ${escapeHtml(pin.run_id)}: ${text(pin.sample_role ?? 'unassigned role')}${pin.block_label === null ? '' : `, block ${text(pin.block_label)}`}</li>`
    )
    .join('');
  const warnings = manifest.warnings
    .map(
      (warning) =>
        `<li data-code="${escapeHtml(warning.code)}">${warning.item_key === null ? '' : `${text(warning.item_key)}: `}${text(warning.message)}</li>`
    )
    .join('');
  const acknowledgements = manifest.acknowledgements
    .map((entry) => `<li>${text(entry.subject)} acknowledged by ${attribution(entry.acknowledged_by)} at ${escapeHtml(entry.acknowledged_at)}</li>`)
    .join('');
  const authors = manifest.authors.map((author) => `<li>${attribution(author)}</li>`).join('');
  const list = (items: string) => (items === '' ? '<p>None.</p>' : `<ul>${items}</ul>`);
  return `<section class="lineage break-before"><h2>Lineage</h2>
<h3>Cohort</h3><table><caption>Consumed runs and their scientific revisions</caption><thead><tr><th scope="col">Run</th><th scope="col" class="numeric">Revision</th></tr></thead><tbody>${runs}</tbody></table>
<p>Catalogue epoch ${escapeHtml(evidence.catalogue_epoch)}, fingerprint ${escapeHtml(evidence.catalog_fingerprint)}.</p>
<h3>Study context</h3>${list(experiments)}
<h3>Conditions</h3>${list(conditions)}
<h3>Response specifications</h3>${list(specs)}
<h3>Sources</h3>${list(sources)}
<h3>Warnings</h3>${list(warnings)}
<h3>Review acknowledgements</h3>${list(acknowledgements)}
<h3>Authors</h3>${list(authors)}
</section>`;
}

const STYLE = `
@page { size: ${PUBLICATION_PROFILE.pageSize}; margin: ${PUBLICATION_PROFILE.pageMarginMm}mm; }
* { animation: none !important; transition: none !important; box-sizing: border-box; }
html { color-scheme: light; }
body { overflow-wrap: anywhere; margin: 0; color: ${PUBLICATION_CHART_THEME.foreground}; background: ${PUBLICATION_CHART_THEME.card}; font: 10.5pt/1.4 ${PUBLICATION_PROFILE.fontFamily}; }
code, .pins dd, .lineage td, cite { font-family: ${PUBLICATION_PROFILE.monoFontFamily}; font-size: 8.5pt; overflow-wrap: anywhere; }
header { border-bottom: 1px solid ${PUBLICATION_CHART_THEME.border}; padding-bottom: 6mm; margin-bottom: 6mm; }
h1 { font-size: 20pt; margin: 0 0 2mm; } h2 { font-size: 14pt; margin: 8mm 0 3mm; break-after: avoid; } h3 { font-size: 11pt; margin: 5mm 0 2mm; break-after: avoid; }
section.item { break-inside: auto; }
section.width-half { width: 50%; }
.break-before { break-before: page; }
figure.chart { margin: 3mm 0; break-inside: avoid; }
figure.chart svg { display: block; width: 100%; height: auto; }
figcaption, .caption { color: ${PUBLICATION_CHART_THEME.mutedForeground}; font-size: 9pt; }
table { width: 100%; border-collapse: collapse; margin: 3mm 0; font-size: 8.5pt; }
caption { text-align: left; font-weight: 600; margin-bottom: 1mm; }
.evidence-table { table-layout: fixed; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
th, td { border: 1px solid ${PUBLICATION_CHART_THEME.border}; padding: 1mm 1.5mm; text-align: left; vertical-align: top; overflow-wrap: break-word; }
td small { display: inline-block; max-width: 100%; overflow-wrap: anywhere; }
th.numeric, td.numeric { text-align: right; font-variant-numeric: tabular-nums; }
.facts, .pins { display: grid; grid-template-columns: 34mm minmax(0, 1fr); gap: 0.5mm 3mm; margin: 2mm 0; font-size: 8.5pt; }
dt, dd { min-width: 0; overflow-wrap: anywhere; }
dt { color: ${PUBLICATION_CHART_THEME.mutedForeground}; } dd { margin: 0; }
.kpi { font-size: 12pt; margin: 2mm 0; } .kpi-value { font-size: 22pt; font-weight: 700; }
.notices, .warnings { padding-left: 5mm; margin: 2mm 0; }
.status .glyph { font-weight: 700; } .tone-caution { color: #92400e; } .tone-blocked { color: #991b1b; }
.lineage { font-size: 9pt; }
.lineage h3 { margin-top: 3mm; }
.lineage ul, .citations { padding-left: 5mm; margin: 2mm 0; }
.lineage li, .citations li { margin-bottom: 1.5mm; break-inside: avoid; }
.lineage > :last-child { break-after: avoid; }
footer { break-before: avoid; break-inside: avoid; margin-top: 4mm; border-top: 1px solid ${PUBLICATION_CHART_THEME.border}; padding-top: 3mm; color: ${PUBLICATION_CHART_THEME.mutedForeground}; font-size: 8pt; }
footer p { margin: 0; }
`;

/**
 * The static document for one frozen manifest: inline CSS and SVG, semantic tables,
 * sanitized narrative and lineage. Every item is rendered, nothing is fetched, and no
 * stored string reaches the page unescaped.
 */
export function renderPublicationHtml(
  manifest: PublicationManifest,
  manifestHash: string
): PublicationHtml {
  let chartCount = 0;
  const items = manifest.items.map((item) => {
    const rendered = itemHtml(item);
    chartCount += rendered.charts;
    return rendered.html;
  });
  const published = new Date(manifest.published_at).toISOString();
  const html = `<!DOCTYPE html>
<html lang="${PUBLICATION_PROFILE.locale}">
<head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<title>${text(manifest.title)}</title>
<style>${STYLE}</style>
</head>
<body>
<header>
<h1>${text(manifest.title)}</h1>
<p>Edition ${manifest.edition} of board ${escapeHtml(manifest.board_id)} at revision ${manifest.board_revision}; publication ${escapeHtml(manifest.publication_id)}.</p>
<p>Published ${escapeHtml(published)} (UTC) by ${attribution(manifest.publisher)}.</p>
<p>${manifest.counts.items} items, ${manifest.counts.chart_panels} chart panels, ${manifest.counts.retained_points} retained points, ${manifest.counts.warnings} warnings.</p>
</header>
<main>
${items.join('\n')}
${lineageHtml(manifest)}
</main>
<footer>
<p>Rendered under ${PUBLICATION_PROFILE.name} (${PUBLICATION_PROFILE.pageSize}, ${PUBLICATION_PROFILE.pageMarginMm} mm margins, charts ${PUBLICATION_PROFILE.chartWidth}×${PUBLICATION_PROFILE.chartHeight}, ${PUBLICATION_PROFILE.locale}, ${PUBLICATION_PROFILE.timeZone}). Manifest sha256 ${escapeHtml(manifestHash)}. ECharts ${escapeHtml(echarts.version)}.</p>
</footer>
</body>
</html>
`;
  return { html, echartsVersion: echarts.version, chartCount };
}
