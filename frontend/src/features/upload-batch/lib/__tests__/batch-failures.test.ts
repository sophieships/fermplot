import { describe, expect, it } from 'vitest';
import { batchFile as file } from '../../__tests__/batch-fixtures';
import { failuresCsv } from '../batch-failures';

describe('failuresCsv', () => {
  it('lists each file with a reason, quoting commas and neutralising formulas', () => {
    const csv = failuresCsv([
      file(0, { status: 'ingested' }),
      file(1, {
        filename: 'a, b.csv',
        reason: {
          code: 'value_not_numeric',
          message: 'Say "n/a"',
          row: 4,
          column: 'B',
          cell: '=1+1',
        },
      }),
      file(2, {
        status: 'skipped',
        reason: { code: 'duplicate_ingested', message: null, row: null, column: null, cell: null },
      }),
    ]);

    expect(csv.split('\r\n')).toEqual([
      'file,status,code,message,row,column,cell',
      `"a, b.csv",failed,value_not_numeric,"Say ""n/a""",4,B,'=1+1`,
      'f2.csv,skipped,duplicate_ingested,,,,',
    ]);
  });
});
