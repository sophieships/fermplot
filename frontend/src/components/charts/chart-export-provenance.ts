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

/** Embed UTF-8 scientific provenance without changing the exported PNG's pixels. */
export function pngWithProvenance(dataUrl: string, provenance: ScientificProvenance): string {
  const png = Uint8Array.from(atob(dataUrl.slice(dataUrl.indexOf(',') + 1)), (value) =>
    value.charCodeAt(0)
  );
  const text = new TextEncoder().encode(`fermplot\0\0\0\0\0${JSON.stringify(provenance)}`);
  const chunk = new Uint8Array(text.length + 12);
  const view = new DataView(chunk.buffer);
  view.setUint32(0, text.length);
  chunk.set(new TextEncoder().encode('iTXt'), 4);
  chunk.set(text, 8);
  let crc = 0xffffffff;
  for (const byte of chunk.subarray(4, -4)) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
  }
  view.setUint32(chunk.length - 4, (crc ^ 0xffffffff) >>> 0);
  const output = new Uint8Array(png.length + chunk.length);
  // PNG's final IEND chunk is 12 bytes; ancillary chunks must precede it.
  output.set(png.subarray(0, -12));
  output.set(chunk, png.length - 12);
  output.set(png.subarray(-12), png.length - 12 + chunk.length);
  return `data:image/png;base64,${btoa(Array.from(output, (byte) => String.fromCharCode(byte)).join(''))}`;
}
