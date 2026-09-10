export function requestUrl(input: string | URL | Request) {
  const url = new URL(input instanceof Request ? input.url : input);
  const params = Object.fromEntries(
    [...new Set(url.searchParams.keys())].map((key) => {
      const values = url.searchParams.getAll(key);
      return [key, values.length === 1 ? values[0] : values];
    })
  );
  return { path: url.pathname, params };
}
