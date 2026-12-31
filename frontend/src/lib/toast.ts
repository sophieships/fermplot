import { useEffect, useState } from 'react';
import type { toast as notify } from 'sonner';
import { logError } from '@/lib/error-utils';

type Sonner = typeof import('sonner');
let loading: Promise<Sonner | undefined> | undefined;

function loadSonner() {
  loading ??= import('sonner').catch((error: unknown) => {
    logError(error, { operation: 'loadNotifications' });
    return undefined;
  });
  return loading;
}

export function useSonner() {
  const [sonner, setSonner] = useState<Sonner>();
  useEffect(() => {
    void loadSonner().then(setSonner);
  }, []);
  return sonner;
}

function notification(kind: 'error' | 'success' | 'warning') {
  return (...args: Parameters<typeof notify.error>) => {
    // Callbacks on one promise run in order. Sonner replays them when the Toaster subscribes.
    void loadSonner().then((module) => {
      if (module) module.toast[kind](...args);
      else window.alert(args[0]);
    });
  };
}

export const toast = {
  error: notification('error'),
  success: notification('success'),
  warning: notification('warning'),
};
