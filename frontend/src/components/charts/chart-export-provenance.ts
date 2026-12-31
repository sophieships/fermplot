import type { SeriesDescriptor } from '@/lib/series-identity';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { LIVE_SERIES_REPRESENTATION } from '@/lib/validation/runs.schema';
import type { SERIES_REPRESENTATION } from '@/lib/validation/series.schema';

export interface ScientificProvenance {
  series_representation?: typeof SERIES_REPRESENTATION | typeof LIVE_SERIES_REPRESENTATION;
  series_descriptors?: readonly SeriesDescriptor[];
  input_revisions: readonly { run_id: string; data_revision: DataRevision }[];
  calculation_version?: number;
  catalog_fingerprint: string;
  fingerprint?: string;
}

function chunk(type: string, data: Uint8Array) {
  const bytes = new Uint8Array(data.length + 12);
  const view = new DataView(bytes.buffer);
  view.setUint32(0, data.length);
  bytes.set(new TextEncoder().encode(type), 4);
  bytes.set(data, 8);
  let crc = 0xffffffff;
  for (const byte of bytes.subarray(4, -4)) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  view.setUint32(bytes.length - 4, (crc ^ 0xffffffff) >>> 0);
  return bytes;
}

/** PNG physical dimensions must precede IDAT. Replace the browser's 96 dpi tag. */
export function pngWithProvenance(dataUrl: string, metadata: object, dpi: number) {
  const png = Uint8Array.from(atob(dataUrl.slice(dataUrl.indexOf(',') + 1)), (v) =>
    v.charCodeAt(0)
  );
  const view = new DataView(png.buffer);
  const density = new Uint8Array(9);
  const tag = new DataView(density.buffer);
  tag.setUint32(0, Math.round(dpi / 0.0254));
  tag.setUint32(4, Math.round(dpi / 0.0254));
  density[8] = 1;
  const pieces = [png.subarray(0, 33), chunk('pHYs', density)];
  for (let i = 33; i < png.length - 12; i += view.getUint32(i) + 12) {
    if (view.getUint32(i + 4) !== 0x70485973)
      pieces.push(png.subarray(i, i + view.getUint32(i) + 12));
  }
  pieces.push(
    chunk('iTXt', new TextEncoder().encode(`fermplot\0\0\0\0\0${JSON.stringify(metadata)}`)),
    png.subarray(-12)
  );
  return new Blob(pieces, { type: 'image/png' });
}
