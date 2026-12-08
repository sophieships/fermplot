import { RuleTester } from 'eslint';
import rule from './no-helper-text.mjs';

const ruleTester = new RuleTester({
  languageOptions: {
    ecmaVersion: 2022,
    sourceType: 'module',
    parserOptions: { ecmaFeatures: { jsx: true } },
  },
});

ruleTester.run('no-helper-text', rule, {
  valid: [
    '<DialogDescription className="sr-only">Rename the run.</DialogDescription>;',
    "<DialogDescription className={'sr-only'}>Rename the run.</DialogDescription>;",
    '<SheetHeader className="sr-only"><SheetTitle>Sidebar</SheetTitle><SheetDescription>Menu.</SheetDescription></SheetHeader>;',
    '<AlertDialogDescription>This deletes the run and its measurements.</AlertDialogDescription>;',
    '<div><h3>Runs</h3><Table /></div>;',
    '<div><h3>Runs</h3><p className="text-sm">Plain text.</p></div>;',
    '<div><Button /><p className="text-muted-foreground">Saved 2 minutes ago.</p></div>;',
    '<div><h3>Runs</h3><p className={cn("text-muted-foreground", className)}>x</p></div>;',
  ],
  invalid: [
    {
      code: '<CardHeader><CardTitle>Recent runs</CardTitle><CardDescription>The newest runs.</CardDescription></CardHeader>;',
      errors: [{ messageId: 'description', data: { name: 'CardDescription' } }],
    },
    {
      code: '<DialogDescription>Preferences for this browser.</DialogDescription>;',
      errors: [{ messageId: 'description', data: { name: 'DialogDescription' } }],
    },
    {
      code: "<DialogDescription className={open ? undefined : 'sr-only'}>Copy.</DialogDescription>;",
      errors: [{ messageId: 'description' }],
    },
    {
      code: '<div>\n  <h1>Critical Error</h1>\n  <p className="mb-6 text-muted-foreground">Something went wrong.</p>\n</div>;',
      errors: [{ messageId: 'subtitle' }],
    },
    {
      code: '<CardHeader><CardTitle>Activity</CardTitle><span className="text-xs text-muted-foreground">Per day, in UTC</span></CardHeader>;',
      errors: [{ messageId: 'subtitle' }],
    },
  ],
});
