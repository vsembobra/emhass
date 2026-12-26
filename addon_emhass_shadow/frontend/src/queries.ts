import { QueryClient } from '@tanstack/preact-query';

// A history refresh is one snapshot. Keep ongoing requests shared, and
// always refresh on explicit entry or after backfill. No persistent storage.
const client = new QueryClient({
  defaultOptions: { queries: { retry: false, networkMode: 'always', gcTime: 60_000 } },
});
export function readHistory() {
  return client.fetchQuery({
    queryKey: ['history'],
    queryFn: ({ signal }) =>
      Promise.all([
        fetch('api/history', { signal }).then((r) => (r.ok ? r.json() : [])),
        fetch('api/metrics', { signal }).then((r) => (r.ok ? r.json() : { days: [] })),
        fetch('api/daily', { signal }).then((r) => (r.ok ? r.json() : { days: [] })),
      ]),
  });
}
