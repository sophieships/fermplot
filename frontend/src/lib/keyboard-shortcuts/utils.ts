declare global {
  interface Navigator {
    userAgentData?: {
      platform: string;
      mobile: boolean;
      brands: Array<{ brand: string; version: string }>;
    };
  }
}

export function getIsMac(): boolean {
  if (typeof window === 'undefined') return false;

  if (navigator.userAgentData?.platform) {
    return navigator.userAgentData.platform.toLowerCase() === 'macos';
  }

  return /mac/i.test(navigator.userAgent);
}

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

export function formatShortcutKey(key: string, isMac: boolean): string {
  const modifier = isMac ? '⌘' : 'Ctrl';
  const displayKey = key === '/' ? '?' : key.toUpperCase();
  return `${modifier} + ${displayKey}`;
}
