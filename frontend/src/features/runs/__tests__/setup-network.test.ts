import { expect, it } from 'vitest';

it('rejects unmocked network access with an actionable diagnostic', async () => {
  const url = 'http://localhost:3000/unexpected';

  await expect(fetch(url)).rejects.toThrow(
    `Unexpected fetch to "${url}". Mock fetch or the relevant API seam in this test.`
  );
});
