import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useState } from 'react';
import type { AssayReaderName } from '@/lib/api/endpoints/source-files';
import { type UploadLimits, uploadAPI } from '@/lib/api/endpoints/upload';
import { logError } from '@/lib/error-utils';
import type { ReadAs } from '../components/upload-read-options';
import type { ReviewFile } from './use-staged-file';

type ReadLimits = Pick<
  UploadLimits,
  'accepted_extensions' | 'station_extensions' | 'assay_readers' | 'specified_schema_extensions'
>;

// Until the limits are read, only the plain parsers' own extension skips layout review.
const UNREAD_LIMITS: ReadLimits = {
  accepted_extensions: ['.csv'],
  specified_schema_extensions: [],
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

function readChoices(file: ReviewFile, limits: ReadLimits): ReadAs[] {
  const dot = file.name.lastIndexOf('.');
  const extension = dot < 0 ? '' : file.name.slice(dot).toLowerCase();
  if (limits.station_extensions.includes(extension)) return ['ambr250_station'];
  const readers: ReadAs[] = limits.assay_readers
    .filter((format) => format.extensions.includes(extension))
    .map((format) => format.reader)
    .filter(isAssayReader);
  if (limits.specified_schema_extensions.includes(extension)) readers.push('specified_schema');
  if (limits.accepted_extensions.includes(extension)) {
    return ['timeseries', 'assay', ...readers, 'layout'];
  }
  return [...readers, 'layout'];
}

/** The ways the upload route can read this file, by its extension, and the way chosen. */
export function useReadChoices(file: ReviewFile | null) {
  const { data } = useQuery({
    queryKey: ['upload', 'limits'],
    queryFn: ({ signal }) => uploadAPI.limits({ signal }),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const choices = useMemo(
    () => (file ? readChoices(file, data ?? UNREAD_LIMITS) : []),
    [file, data]
  );
  const [picked, setPicked] = useState<{ file: ReviewFile; readAs: ReadAs } | null>(null);
  const [inferred, setInferred] = useState<{
    file: ReviewFile;
    readAs: ReadAs | null;
    suggestion?: AssayReaderName | null;
  } | null>(null);
  const infers = choices.includes('timeseries') || choices.some(isAssayReader);

  useEffect(() => {
    if (!file || 'stagedId' in file || !infers) return;
    const controller = new AbortController();
    uploadAPI
      .inferFileKind(file, { signal: controller.signal })
      .then(({ file_kind, reader, suggestion }) => {
        let readAs: ReadAs | null = file_kind === null ? 'layout' : null;
        if (file_kind === 'timeseries' || file_kind === 'assay') readAs = file_kind;
        if (reader && choices.includes(reader)) readAs = reader;
        if (readAs && !choices.includes(readAs)) readAs = null;
        setInferred({ file, readAs: suggestion ? null : readAs, suggestion });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return;
        logError(error, { operation: 'inferFileKind' });
        setInferred({ file, readAs: null });
      });
    return () => controller.abort();
  }, [file, infers, choices]);

  const setReadAs = useCallback(
    (readAs: ReadAs) => {
      if (file) setPicked({ file, readAs });
    },
    [file]
  );
  const defaults = choices.filter((choice) => choice !== 'specified_schema');
  const only = defaults.length === 1 ? defaults[0] : null;
  const inbox = file && 'stagedId' in file ? file.inbox : null;
  const readAs =
    (picked?.file === file ? picked.readAs : null) ??
    (inbox ? (inbox.reader ?? inbox.file_kind ?? 'layout') : null) ??
    only ??
    (inferred?.file === file ? inferred.readAs : null);
  const inferring = !inbox && file !== null && infers && inferred?.file !== file;

  return {
    choices,
    readAs,
    setReadAs,
    inferring,
    suggestion: inbox?.suggestion ?? (inferred?.file === file ? inferred.suggestion : null),
  };
}
