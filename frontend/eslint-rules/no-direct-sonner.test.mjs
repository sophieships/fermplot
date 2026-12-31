import tsParser from '@typescript-eslint/parser';
import { RuleTester } from 'eslint';
import rule from './no-direct-sonner.mjs';

const ruleTester = new RuleTester({ languageOptions: { parser: tsParser } });

ruleTester.run('no-direct-sonner', rule, {
  valid: [
    "import { toast } from '@/lib/toast';",
    "import type { ToasterProps } from 'sonner';",
    "import { type ToasterProps } from 'sonner';",
    "type Sonner = typeof import('sonner');",
  ],
  invalid: [
    "import { toast } from 'sonner';",
    "import { type ToasterProps, toast as notify } from 'sonner';",
    "import * as sonner from 'sonner';",
    "import 'sonner';",
    "export { toast } from 'sonner';",
    "export * from 'sonner';",
    "const sonner = await import('sonner');",
  ].map((code) => ({ code, errors: [{ message: /@\/lib\/toast/ }] })),
});
