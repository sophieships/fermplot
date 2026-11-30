import { z } from 'zod';

// Zod compiles parsers with `new Function`, which the CSP's script-src 'self' refuses. It probes
// for that when a schema is built, so `main.tsx` imports this before any module that builds one.
z.config({ jitless: true });
