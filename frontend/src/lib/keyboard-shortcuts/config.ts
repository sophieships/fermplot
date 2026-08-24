import type { KeyboardShortcut } from './types';

/**
 * Central configuration for all keyboard shortcuts.
 *
 * Add new shortcuts here to register them globally.
 */
export const KEYBOARD_SHORTCUTS: KeyboardShortcut[] = [
  // Navigation shortcuts
  {
    id: 'nav-dashboard',
    key: 'd',
    description: 'Go to Dashboard',
    category: 'navigation',
    action: { type: 'navigate', path: '/' },
  },
  {
    id: 'nav-runs',
    key: 'r',
    description: 'Go to Runs',
    category: 'navigation',
    action: { type: 'navigate', path: '/runs' },
  },
  {
    id: 'nav-upload',
    key: 'u',
    description: 'Go to Upload',
    category: 'navigation',
    action: { type: 'navigate', path: '/upload' },
  },
  // Not the mnemonic letters: the handler calls preventDefault on whatever it matches,
  // so binding Analytics to A and Compare to C would take select-all and copy away from
  // every page. G ("graphs") and Y are the nearest keys whose browser default is either
  // inert here or only meaningful with a find bar already open.
  {
    id: 'nav-analytics',
    key: 'g',
    description: 'Go to Analytics',
    category: 'navigation',
    action: { type: 'navigate', path: '/analytics' },
  },
  {
    id: 'nav-compare',
    key: 'y',
    description: 'Go to Compare',
    category: 'navigation',
    action: { type: 'navigate', path: '/analytics/compare' },
  },
  // Action shortcuts
  {
    id: 'toggle-sidebar',
    key: 'b',
    description: 'Toggle sidebar',
    category: 'actions',
    action: { type: 'toggleSidebar' },
  },
  // Modal shortcuts
  {
    id: 'open-search',
    key: 'k',
    description: 'Open search',
    category: 'modals',
    action: { type: 'openModal', modalId: 'search' },
  },
  {
    id: 'open-shortcuts-help',
    key: '/',
    description: 'Show keyboard shortcuts',
    category: 'modals',
    action: { type: 'openModal', modalId: 'keyboardShortcuts' },
  },
];
