/**
 * RFC 4180 records: a quoted field may hold commas, doubled quotes and line breaks. A quote left
 * open swallows the records after it, so text after a closing quote is refused as well.
 */
export function parseCsv(text: string, delimiter: ',' | '\t' = ','): string[][] | string {
  const records: string[][] = [];
  let record: string[] = [];
  let cell = '';
  let quoted = false;
  let closed = false;
  const misquoted = () =>
    `Row ${records.length + 1} of the ${delimiter === ',' ? 'CSV' : 'paste'} has a missing or misplaced quote.`;
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (quoted && char === '"' && text[index + 1] === '"') {
      cell += '"';
      index += 1;
    } else if (char === '"' && (quoted || (cell.trim() === '' && !closed))) {
      if (!quoted) cell = '';
      closed = quoted;
      quoted = !quoted;
    } else if (!quoted && (char === delimiter || char === '\n' || char === '\r')) {
      record.push(cell);
      cell = '';
      closed = false;
      if (char !== delimiter) {
        records.push(record);
        record = [];
        if (char === '\r' && text[index + 1] === '\n') index += 1;
      }
    } else if (closed && char.trim() !== '') {
      return misquoted();
    } else {
      cell += char;
    }
  }
  if (quoted) return misquoted();
  if (cell !== '' || record.length > 0) records.push([...record, cell]);
  return records;
}
