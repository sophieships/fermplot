import { z } from 'zod';

// Zod compiles parsers with `new Function`, which the CSP's script-src 'self' refuses. It probes
// for that when a schema is built, so this must run first: `main.tsx` imports it first for the
// dev server, and the build puts it in Zod's own chunk (vite.config.ts).
z.config({ jitless: true });
