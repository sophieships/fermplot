import { describe, expect, it } from 'vitest';
import {
  alignsWithServer,
  cellOf,
  mappableHeaders,
  readScreeningCsv,
} from '../lib/screening-file';

describe('readScreeningCsv', () => {
  it('normalizes the header the way the parser does', () => {
    const read = readScreeningCsv('﻿  Plate_Key ,Well,OD600\r\nP1,A1,0.4\r\n');
    expect(read.headers).toEqual(['Plate_Key', 'Well', 'OD600']);
    expect(read.keys).toEqual(['plate_key', 'well', 'od600']);
  });

  it('keeps quoted commas, doubled quotes and embedded newlines in one field', () => {
    const read = readScreeningCsv('a,b\n"one, two","he said ""no""\nagain"\n');
    expect(read.records).toHaveLength(1);
    expect(read.records[0].cells).toEqual(['one, two', 'he said "no"\nagain']);
  });

  it('numbers a record by the physical line it ends on', () => {
    const read = readScreeningCsv('a,b\n1,2\n"3\n4",5\n6,7\n');
    expect(read.records.map((record) => record.line)).toEqual([2, 4, 5]);
  });

  it('skips a row whose every cell is blank, as the parser does', () => {
    const read = readScreeningCsv('a,b\n1,2\n , \n3,4\n');
    expect(read.records.map((record) => record.cells)).toEqual([
      ['1', '2'],
      ['3', '4'],
    ]);
  });

  it('reports an unterminated quote instead of inventing a record boundary', () => {
    const read = readScreeningCsv('a,b\n"open,2\n');
    expect(read.unbalancedQuote).toBe(true);
    expect(alignsWithServer(read, { row_count: 1, problem_total: 0 })).toBe(false);
  });

  it('reads a cell by its normalized header and trims it', () => {
    const read = readScreeningCsv('Plate_Key,Well\n P1 ,A01\n');
    expect(cellOf(read, read.records[0], 'plate_key')).toBe('P1');
    expect(cellOf(read, read.records[0], 'absent')).toBe('');
  });
});

describe('alignsWithServer', () => {
  const read = readScreeningCsv('plate_key,well\nP1,A01\nP1,A02\n');

  it('holds when the parser found nothing wrong and read the same rows', () => {
    expect(alignsWithServer(read, { row_count: 2, problem_total: 0 })).toBe(true);
  });

  it('fails while any problem stands, because the parser dropped rows this read kept', () => {
    expect(alignsWithServer(read, { row_count: 2, problem_total: 1 })).toBe(false);
  });

  it('fails on a row-count disagreement', () => {
    expect(alignsWithServer(read, { row_count: 3, problem_total: 0 })).toBe(false);
  });
});

describe('mappableHeaders', () => {
  it('offers every column the parser does not own, once', () => {
    const read = readScreeningCsv('plate_key,well,sample_code,OD600,od600,notes\n');
    expect(mappableHeaders(read, ['plate_key', 'well', 'sample_code'])).toEqual([
      'OD600',
      'notes',
    ]);
  });
});
