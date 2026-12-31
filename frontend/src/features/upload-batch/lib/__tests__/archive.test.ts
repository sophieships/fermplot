import { expect, it } from 'vitest';
import { archive } from '@/__tests__/archive-fixtures';
import { archiveFiles } from '../archive';

async function read(file: File) {
  const rows = [];
  for await (const item of archiveFiles(file)) {
    rows.push([item.path, 'file' in item ? await item.file.text() : item.error]);
  }
  return rows;
}

it('streams a good member even alongside a link, encrypted file and nested archives', async () => {
  const file = await archive([
    ['link.csv', 'target', { unixMode: 0o120777 }],
    ['locked.txt', 'private', { password: 'test', zipCrypto: true }],
    ['inner.zip', 'zip'],
    ['nested.csv', 'PK\x03\x04'],
    ['R1/data.csv', 'Time,pH\n0,7\n', { level: 6 }],
  ]);
  expect(await read(file)).toEqual([
    ['link.csv', expect.stringContaining('Links')],
    ['locked.txt', expect.stringContaining('password')],
    ['inner.zip', expect.stringContaining('nested')],
    ['nested.csv', expect.stringContaining('nested')],
    ['R1/data.csv', 'Time,pH\n0,7\n'],
  ]);
});

it.each(['../run.csv', '/root.csv', 'C:/file.csv', '..\\run.csv'])('refuses %s', async (path) => {
  expect(await read(await archive([[path, 'data']]))).toEqual([
    [path, expect.stringContaining('Unsafe path')],
  ]);
});

it('bounds entry count before extracting', async () => {
  const file = await archive(Array.from({ length: 1001 }, (_, i) => [i + '.csv', '']));
  expect(await read(file)).toEqual([['drop.zip', expect.stringContaining('1,000')]]);
});

async function declared(sizes: number[], compressed: number) {
  const file = await archive(sizes.map((_, i) => [i + '.csv', 'a']));
  const bytes = new Uint8Array(await file.arrayBuffer());
  const view = new DataView(bytes.buffer);
  let index = 0;
  for (let i = 0; i < bytes.length - 4; i++) {
    if (view.getUint32(i, true) === 0x02014b50) {
      view.setUint32(i + 20, compressed, true);
      view.setUint32(i + 24, sizes[index++], true);
    }
  }
  return read(new File([bytes], file.name));
}

it('bounds each file', async () => {
  expect(await declared([52428801], 1000000)).toEqual([
    ['0.csv', expect.stringContaining('50 MiB')],
  ]);
});

it('bounds total expansion', async () => {
  expect(await declared([50000000, 50000000, 50000000], 1000000)).toEqual([
    ['drop.zip', expect.stringContaining('128 MiB')],
  ]);
});

it('bounds compression ratio', async () => {
  expect(await declared([101], 1)).toEqual([['0.csv', expect.stringContaining('100 to 1')]]);
});

it('refuses corrupt bytes', async () => {
  expect(await read(new File(['bad bytes'], 'bad.zip'))).toEqual([
    ['bad.zip', expect.stringContaining('Cannot read')],
  ]);
});
