'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import { speciesAPI } from '@/lib/api/endpoints/species';
import { useCurrentUser } from '@/providers/auth-provider';

export const SPECIES_PAGE_SIZE = 50;

export function useSpecies() {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);

  const query = useQuery({
    queryKey: ['species', scopeKey, { search: search || undefined, offset }],
    queryFn: ({ signal }) =>
      speciesAPI.list(
        { search: search || undefined, limit: SPECIES_PAGE_SIZE, offset },
        { signal }
      ),
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === scopeKey ? previous : undefined,
  });

  const debouncedSetSearch = useDebouncedCallback((value: string) => {
    setSearch(value.trim());
    setOffset(0);
  }, 300);

  return {
    species: query.data?.species ?? [],
    total: query.data?.total ?? 0,
    offset,
    setOffset,
    search,
    setSearch: debouncedSetSearch,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    refetch: query.refetch,
  };
}
