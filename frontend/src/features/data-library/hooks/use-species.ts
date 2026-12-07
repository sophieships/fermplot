'use client';

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useDebouncedCallback } from 'use-debounce';
import { speciesAPI } from '@/lib/api/endpoints/species';
import { useCurrentUser } from '@/providers/auth-provider';

export const SPECIES_PAGE_SIZE = 50;

export function useSpecies(initialSpecies = '') {
  const { scopeKey } = useCurrentUser();
  const [search, setSearch] = useState(initialSpecies);
  const [offset, setOffset] = useState(0);
  const filter =
    search && search === initialSpecies ? { name: search } : { search: search || undefined };

  const query = useQuery({
    queryKey: ['species', scopeKey, { ...filter, offset }],
    queryFn: ({ signal }) =>
      speciesAPI.list({ ...filter, limit: SPECIES_PAGE_SIZE, offset }, { signal }),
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
