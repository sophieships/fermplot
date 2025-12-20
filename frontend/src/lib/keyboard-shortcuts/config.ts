import type { KeyboardShortcut } from "./types";

/**
 * Central configuration for all keyboard shortcuts.
 *
 * Add new shortcuts here to register them globally.
 */
export const KEYBOARD_SHORTCUTS: KeyboardShortcut[] = [
  // Navigation shortcuts
  {
    id: "nav-dashboard",
    key: "d",
    description: "Go to Dashboard",
    category: "navigation",
    action: { type: "navigate", path: "/" },
  },
  {
    id: "nav-runs",
    key: "r",
    description: "Go to Runs",
    category: "navigation",
    action: { type: "navigate", path: "/runs" },
  },
  {
    id: "nav-upload",
    key: "u",
    description: "Go to Upload",
    category: "navigation",
    action: { type: "navigate", path: "/upload" },
  },
  // Action shortcuts
  {
    id: "toggle-sidebar",
    key: "b",
    description: "Toggle sidebar",
    category: "actions",
    action: { type: "toggleSidebar" },
  },
  // Modal shortcuts
  {
    id: "open-search",
    key: "k",
    description: "Open search",
    category: "modals",
    action: { type: "openModal", modalId: "search" },
  },
  {
    id: "open-shortcuts-help",
    key: "/",
    description: "Show keyboard shortcuts",
    category: "modals",
    action: { type: "openModal", modalId: "keyboardShortcuts" },
  },
];
