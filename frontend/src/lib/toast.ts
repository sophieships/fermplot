import { useSyncExternalStore } from 'react';
import type { toast as notify } from 'sonner';

type Sonner = typeof import('sonner');
let sonner: Sonner | undefined;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useSonner() {
  return useSyncExternalStore(subscribe, () => sonner);
}

function notification(kind: 'error' | 'success' | 'warning') {
  return (...args: Parameters<typeof notify.error>) => {
    void import('sonner').then((module) => {
      // Sonner replays pending messages when the root Toaster subscribes.
      module.toast[kind](...args);
      if (!sonner) {
        sonner = module;
        for (const listener of listeners) listener();
      }
    });
  };
}

export const toast = {
  error: notification('error'),
  success: notification('success'),
  warning: notification('warning'),
};
