'use client';

import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { isAPIError, isUnsentRequest } from '@/lib/api/errors';
import { newIdempotencyKey } from '@/lib/api/idempotency';
import type { ReportPublicationReceipt } from '@/lib/validation/reports.schema';
import type { ReportExportReceipt } from '@/lib/validation/report-exports.schema';
import { useCurrentUser } from '@/providers/auth-provider';
import { reportRefusal, reportRefusalCode } from '../lib/report-refusals';

type Receipt = ReportPublicationReceipt | ReportExportReceipt;
const IDLE = {
  busy: false,
  error: null as string | null,
  reviewRequired: false,
  receipt: null as Receipt | null,
};

export function useReportCommand() {
  const { scopeKey } = useCurrentUser();
  const client = useQueryClient();
  const [state, setState] = useState(IDLE);
  const retained = useRef<{ signature: string; key: string } | null>(null);
  const busy = useRef(false);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);

  async function run<T extends Receipt>(
    identity: unknown,
    send: (key: string) => Promise<T>
  ): Promise<T | null> {
    if (busy.current) return null;
    busy.current = true;
    const signature = JSON.stringify([scopeKey, identity]);
    const key =
      retained.current?.signature === signature
        ? retained.current.key
        : newIdempotencyKey();
    retained.current = { signature, key };
    setState({ ...IDLE, busy: true });
    try {
      const receipt = await send(key);
      retained.current = null;
      if (active.current) setState({ ...IDLE, receipt });
      await client.invalidateQueries({ queryKey: ['reports', scopeKey] });
      return receipt;
    } catch (error) {
      if (!active.current) return null;
      if (isUnsentRequest(error)) {
        retained.current = null;
        setState({
          ...IDLE,
          error: 'This review is not one the server accepts, so nothing was sent.',
        });
      } else if (
        isAPIError(error) &&
        (error.status < 500 ||
          ['export_unavailable', 'capability_unavailable'].includes(reportRefusalCode(error) ?? ''))
      ) {
        const code = reportRefusalCode(error);
        if (code !== 'command_busy') retained.current = null;
        setState({
          ...IDLE,
          error: reportRefusal(error),
          reviewRequired:
            code === 'publication_inputs_changed' ||
            code === 'precondition_failed' ||
            code === 'publication_pin_mismatch',
        });
      } else {
        setState({
          ...IDLE,
          error:
            'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.',
        });
      }
      return null;
    } finally {
      busy.current = false;
    }
  }
  return {
    ...state,
    run,
    reset: () => {
      retained.current = null;
      setState(IDLE);
    },
  };
}
