'use client';

import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import type { AssayReaderName } from '@/lib/api/endpoints/source-files';
import { type UploadLimits, uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import type { ReadAs } from '../components/upload-read-options';

type ReadLimits = Pick<
  UploadLimits,
  'accepted_extensions' | 'station_extensions' | 'assay_readers'
>;

// Until the limits are read, only the plain parsers' own extension skips layout review.
const UNREAD_LIMITS: ReadLimits = {
  accepted_extensions: ['.csv'],
  station_extensions: [],
  assay_readers: [],
};

const ASSAY_READERS: readonly string[] = [
  'cedex_bio_ht',
  'vi_cell_xr',
  'nucleoview',
] satisfies AssayReaderName[];

/** Whether this choice reads the file with an analyser reader. */
export function isAssayReader(value: string | null): value is AssayReaderName {
  return value !== null && ASSAY_READERS.includes(value);
}

function readChoices(file: File, limits: ReadLimits): ReadAs[] {
  const dot = file.name.lastIndexOf('.');
  const extension = dot < 0 ? '' : file.name.slice(dot).toLowerCase();
  if (limits.station_extensions.includes(extension)) return ['ambr250_station'];
  const readers = limits.assay_readers
    .filter((format) => format.extensions.includes(extension))
    .map((format) => format.reader)
    .filter(isAssayReader);
  if (limits.accepted_extensions.includes(extension)) {
    return ['timeseries', 'assay', ...readers, 'layout'];
  }
  return [...readers, 'layout'];
}

/** The ways the upload route can read this file, by its extension, and the way chosen. */
export function useReadChoices(file: File | null) {
  const { data } = useQuery({
    queryKey: ['upload', 'limits'],
    queryFn: ({ signal }) => uploadAPI.limits({ signal }),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const choices = useMemo(
    () => (file ? readChoices(file, data ?? UNREAD_LIMITS) : []),
    [file, data]
  );
  // Null until the header is read or the person picks: a kind picks the parser, `layout` the review.
  const [readAs, setReadAs] = useState<ReadAs | null>(null);
  const [inferring, setInferring] = useState(false);

  useEffect(() => {
    setReadAs(null);
    if (!file) return;
    if (!choices.includes('timeseries')) {
      if (choices.length === 1) setReadAs(choices[0] ?? 'layout');
      return;
    }
    const controller = new AbortController();
    setInferring(true);
    uploadAPI
      .inferFileKind(file, { signal: controller.signal })
      .then((inference) => setReadAs((chosen) => chosen ?? inference.file_kind ?? 'layout'))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) logError(error, { operation: 'inferFileKind' });
      })
      .finally(() => {
        if (!controller.signal.aborted) setInferring(false);
      });
    return () => controller.abort();
  }, [file, choices]);

  return { choices, readAs, setReadAs, inferring };
}
