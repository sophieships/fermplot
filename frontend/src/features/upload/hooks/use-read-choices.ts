'use client';

import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { type UploadLimits, uploadAPI } from '@/lib/api/endpoints/upload';
import type { ReadAs } from '../components/upload-read-options';

// Until the limits are read, only the plain parsers' own extension skips layout review.
const UNREAD_LIMITS: Pick<UploadLimits, 'accepted_extensions' | 'station_extensions'> = {
  accepted_extensions: ['.csv'],
  station_extensions: [],
};

function readChoices(file: File, limits: typeof UNREAD_LIMITS): ReadAs[] {
  const dot = file.name.lastIndexOf('.');
  const extension = dot < 0 ? '' : file.name.slice(dot).toLowerCase();
  if (limits.station_extensions.includes(extension)) return ['ambr250_station'];
  if (limits.accepted_extensions.includes(extension)) return ['timeseries', 'assay', 'layout'];
  return ['layout'];
}

/** The ways the upload route can read this file, by its extension. */
export function useReadChoices(file: File | null): ReadAs[] {
  const { data } = useQuery({
    queryKey: ['upload', 'limits'],
    queryFn: ({ signal }) => uploadAPI.limits({ signal }),
    staleTime: Number.POSITIVE_INFINITY,
  });
  return useMemo(() => (file ? readChoices(file, data ?? UNREAD_LIMITS) : []), [file, data]);
}
