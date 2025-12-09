/**
 * Utility functions for keyboard shortcuts.
 */

/**
 * Detect if the user is on macOS.
 *
 * Returns false during SSR for hydration safety.
 */
export function getIsMac(): boolean {
  if (typeof window === "undefined") return false;
  return navigator.platform.toUpperCase().indexOf("MAC") >= 0;
}

/**
 * Check if the event target is an input element where shortcuts should be disabled.
 *
 * Prevents shortcuts from firing when the user is typing in form fields.
 */
export function isInputElement(target: EventTarget | null): boolean {
  if (!target || !(target instanceof HTMLElement)) return false;

  const tagName = target.tagName.toLowerCase();
  const isInput =
    tagName === "input" || tagName === "textarea" || tagName === "select";
  const isContentEditable = target.isContentEditable;

  return isInput || isContentEditable;
}

/**
 * Format a shortcut key for display based on platform.
 *
 * Args:
 *   key: The key character (e.g., "d", "/").
 *   isMac: Whether the user is on macOS.
 *
 * Returns:
 *   Formatted string like "⌘ + D" or "Ctrl + D".
 */
export function formatShortcutKey(key: string, isMac: boolean): string {
  const modifier = isMac ? "⌘" : "Ctrl";
  const displayKey = key === "/" ? "?" : key.toUpperCase();
  return `${modifier} + ${displayKey}`;
}
