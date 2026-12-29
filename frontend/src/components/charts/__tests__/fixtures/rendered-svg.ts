import type { ECharts } from 'echarts/core';
import { vNodeToString } from 'zrender/lib/svg/core.js';
import type SVGPainter from 'zrender/lib/svg/Painter.js';

/**
 * The SVG a browser would show. `renderToSVGString` writes circles and polygons in place of the
 * paths that `willUpdate` keeps.
 */
export function chartSvg(chart: ECharts): string {
  const painter = chart.getZr().painter as SVGPainter;
  return vNodeToString(painter.renderToVNode({ willUpdate: true }));
}

interface SvgElement {
  attributes: Record<string, string>;
  text: string;
}

const ENTITIES: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" };

/** The `tag` elements of an SVG string that ECharts drew, which nests no element in a text. */
export function svgElements(svg: string, tag: 'text' | 'path'): SvgElement[] {
  return [...svg.matchAll(new RegExp(`<${tag}\\b([^>]*)>([^<]*)`, 'g'))].map(
    ([, attributes, text]) => ({
      attributes: Object.fromEntries(
        [...attributes.matchAll(/([\w-]+)="([^"]*)"/g)].map(([, name, value]) => [name, value])
      ),
      text: text.replace(/&(amp|lt|gt|quot|#39);/g, (_, entity: string) => ENTITIES[entity]),
    })
  );
}
