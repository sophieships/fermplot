import type { KeyboardShortcut } from './types';

export const KEYBOARD_SHORTCUTS: KeyboardShortcut[] = [
  {
    id: 'nav-dashboard',
    key: 'd',
    description: 'Go to dashboard',
    category: 'navigation',
    action: { type: 'navigate', path: '/' },
  },
  {
    id: 'nav-runs',
    key: 'r',
    description: 'Go to runs',
    category: 'navigation',
    action: { type: 'navigate', path: '/runs' },
  },
  {
    id: 'nav-upload',
    key: 'u',
    description: 'Go to upload',
    category: 'navigation',
    action: { type: 'navigate', path: '/upload' },
  },
  // Not A and C: the handler calls preventDefault on any match, which would take select-all
  // and copy away from every page.
  {
    id: 'nav-analytics',
    key: 'g',
    description: 'Go to analytics',
    category: 'navigation',
    action: { type: 'navigate', path: '/analytics' },
  },
  {
    id: 'nav-compare',
    key: 'y',
    description: 'Go to compare',
    category: 'navigation',
    action: { type: 'navigate', path: '/analytics/compare' },
  },
  {
    id: 'toggle-sidebar',
    key: 'b',
    description: 'Toggle sidebar',
    category: 'actions',
    action: { type: 'toggleSidebar' },
  },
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
