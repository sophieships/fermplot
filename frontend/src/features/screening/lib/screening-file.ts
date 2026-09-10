/**
 * A display-only read of the file the reviewer selected, so the mapping picker can offer the
 * real headers and the review can show each row's declared lineage.
 *
 * Nothing here validates: the server's problem list is the only verdict on a file. A read is
 * shown to the reviewer only while `alignsWithServer` holds, so a disagreement between this
 * reading and the parser's hides the local table instead of describing rows the server never
 * saw.
 */
const BOM = /^﻿+/;

export interface ScreeningFileRecord {
  /** Physical line the record ends on, the number `csv.reader.line_num` reports. */
  line: number;
  cells: string[];
}

export interface ScreeningFileRead {
  /** Header text with the byte-order mark and outer whitespace removed. */
  headers: string[];
  /** Lower-cased headers, the form the mapping and the parser agree on. */
  keys: string[];
  records: ScreeningFileRecord[];
  /** The read ended inside an open quote, so no record boundary can be trusted. */
  unbalancedQuote: boolean;
}

const EMPTY: ScreeningFileRead = { headers: [], keys: [], records: [], unbalancedQuote: false };

export function readScreeningCsv(text: string): ScreeningFileRead {
  const source = text.replace(BOM, '');
  const rows: ScreeningFileRecord[] = [];
  let cells: string[] = [];
  let field = '';
  let quoted = false;
  let line = 1;
  let index = 0;
  const endRecord = () => {
    cells.push(field);
    rows.push({ line, cells });
    cells = [];
    field = '';
  };
  while (index < source.length) {
    const character = source[index];
    if (quoted) {
      if (character === '"' && source[index + 1] === '"') {
        field += '"';
        index += 2;
        continue;
      }
      if (character === '"') {
        quoted = false;
        index += 1;
        continue;
      }
      if (character === '\r' || character === '\n') {
        if (character === '\r' && source[index + 1] === '\n') index += 1;
        field += '\n';
        line += 1;
        index += 1;
        continue;
      }
      field += character;
      index += 1;
      continue;
    }
    if (character === '"' && field === '') {
      quoted = true;
      index += 1;
      continue;
    }
    if (character === ',') {
      cells.push(field);
      field = '';
      index += 1;
      continue;
    }
    if (character === '\r' || character === '\n') {
      if (character === '\r' && source[index + 1] === '\n') index += 1;
      endRecord();
      line += 1;
      index += 1;
      continue;
    }
    field += character;
    index += 1;
  }
  if (field !== '' || cells.length > 0) endRecord();
  if (rows.length === 0) return EMPTY;
  const [header, ...body] = rows;
  const headers = header.cells.map((cell) => cell.replace(BOM, '').trim());
  return {
    headers,
    keys: headers.map((name) => name.toLowerCase()),
    records: body.filter((record) => record.cells.some((cell) => cell.trim() !== '')),
    unbalancedQuote: quoted,
  };
}

export function cellOf(read: ScreeningFileRead, record: ScreeningFileRecord, key: string): string {
  const index = read.keys.indexOf(key);
  if (index < 0) return '';
  return (record.cells[index] ?? '').trim();
}

/**
 * Whether this reading may be shown beside the server's. It may only when the server found
 * nothing wrong with the file and read exactly as many rows as this did; any other file is
 * described by the problem list alone.
 */
export function alignsWithServer(
  read: ScreeningFileRead,
  server: { row_count: number; problem_total: number }
): boolean {
  return (
    !read.unbalancedQuote &&
    server.problem_total === 0 &&
    read.records.length === server.row_count &&
    read.headers.length > 0
  );
}

/** Headers a mapping may claim: every column the parser does not own, each offered once. */
export function mappableHeaders(read: ScreeningFileRead, reserved: readonly string[]): string[] {
  const seen = new Set<string>();
  const offered: string[] = [];
  read.headers.forEach((header, index) => {
    const key = read.keys[index];
    if (key === '' || reserved.includes(key) || seen.has(key)) return;
    seen.add(key);
    offered.push(header);
  });
  return offered;
}
