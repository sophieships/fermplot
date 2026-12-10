import assert from 'node:assert/strict';
import { Linter, RuleTester } from 'eslint';
import rule from './no-helper-text.mjs';

const languageOptions = {
  ecmaVersion: 2022,
  sourceType: 'module',
  parserOptions: { ecmaFeatures: { jsx: true } },
};
const ruleTester = new RuleTester({ languageOptions });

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
    '<DialogDescription className={cn("sr-only", className)}>Rename the run.</DialogDescription>;',
    '<DialogDescription className={clsx(className, "sr-only")}>Rename the run.</DialogDescription>;',
    '<DialogDescription className={`sr-only ${className}`}>Rename the run.</DialogDescription>;',
    '<div><h3>Runs</h3><p className={cn("text-muted-foreground", "sr-only")}>Copy.</p></div>;',
    '<div><h3>Runs</h3><p className={clsx("text-muted-foreground", "sr-only")}>Copy.</p></div>;',
    '<div><h3>Runs</h3><p className={`text-muted-foreground sr-only`}>Copy.</p></div>;',
    '<div className={cn("sr-only", className)}><h3>Runs</h3><p className="text-muted-foreground">Copy.</p></div>;',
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
    {
      code: '<div><h3>Runs</h3>{/* Results for this workspace */}<p className="text-muted-foreground">Recent runs.</p></div>;',
      errors: [{ messageId: 'subtitle' }],
    },
    {
      code: '<DialogDescription className={`${prefix}sr-only`}>Copy.</DialogDescription>;',
      errors: [{ messageId: 'description' }],
    },
    {
      code: '<DialogDescription className={clsx(hidden && "sr-only")}>Copy.</DialogDescription>;',
      errors: [{ messageId: 'description' }],
    },
  ],
});

it('honors a JSX disable directive for the subtitle on the next line', () => {
  const source = `
    <div>
      <h3>Upload</h3>
      {/* eslint-disable-next-line fermplot/no-helper-text -- State the size limit. */}
      <p className="text-muted-foreground">Maximum file size is 20 MB.</p>
    </div>;
  `;
  const messages = new Linter().verify(source, {
    languageOptions,
    linterOptions: { reportUnusedDisableDirectives: 'error' },
    plugins: { fermplot: { rules: { 'no-helper-text': rule } } },
    rules: { 'fermplot/no-helper-text': 'error' },
  });
  assert.deepEqual(messages, []);
});
