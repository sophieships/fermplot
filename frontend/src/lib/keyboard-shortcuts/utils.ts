// Extend Navigator interface for User-Agent Client Hints API (Chrome 90+)
declare global {
  interface Navigator {
    userAgentData?: {
      platform: string;
      mobile: boolean;
      brands: Array<{ brand: string; version: string }>;
    };
  }
}

/** Detect if the user is on macOS. Returns false during SSR. */
export function getIsMac(): boolean {
  if (typeof window === 'undefined') return false;

  // Modern API (Chrome 90+, Edge 90+)
  if (navigator.userAgentData?.platform) {
    return navigator.userAgentData.platform.toLowerCase() === 'macos';
  }

  // Fallback for older browsers (Safari, Firefox)
  return /mac/i.test(navigator.userAgent);
}

/** Check if target is an input element where shortcuts should be disabled. */
export function isInputElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;

  const tagName = target.tagName.toLowerCase();

  return (
    tagName === 'input' ||
    tagName === 'textarea' ||
    tagName === 'select' ||
    target.isContentEditable
  );
}

/** Format a shortcut key for display (e.g., "⌘ + D" or "Ctrl + D"). */
export function formatShortcutKey(key: string, isMac: boolean): string {
  const modifier = isMac ? '⌘' : 'Ctrl';
  const displayKey = key === '/' ? '?' : key.toUpperCase();
  return `${modifier} + ${displayKey}`;
}
