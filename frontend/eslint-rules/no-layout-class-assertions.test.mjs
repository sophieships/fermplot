import { RuleTester } from 'eslint';
import rule from './no-layout-class-assertions.mjs';

const ruleTester = new RuleTester();

ruleTester.run('no-layout-class-assertions', rule, {
  valid: [
    "expect(document.documentElement).toHaveClass('dark');",
    "expect(node).toHaveClass('is-hidden-by-filter', { exact: true });",
    "expect(node).not.toHaveClass('bg-status-neutral-bg');",
    "expect(node).toHaveTextContent('hidden');",
  ],
  invalid: [
    ...[
      'min-w-0',
      'max-w-full',
      'overflow-x-auto',
      'flex-wrap',
      'grid-cols-2',
      'col-span-2',
      'sm:text-lg',
      'md:table-cell',
      'lg:font-bold',
      'print:break-before-page',
      'h-svh',
      'w-max',
      'flex-none',
      'hidden',
      '[overflow-wrap:anywhere]',
      'has-data-[fill=true]:h-svh',
    ].map((utility) => ({
      code: `expect(node).toHaveClass('${utility}');`,
      errors: [{ messageId: 'layoutClass' }],
    })),
    {
      code: "expect(node).not.toHaveClass('selected hidden', { exact: true });",
      errors: [{ messageId: 'layoutClass' }],
    },
    {
      code: "expect(node)['toHaveClass']('selected', 'data-[side=right]:max-md:max-w-sm!');",
      errors: [{ messageId: 'layoutClass' }],
    },
    {
      code: 'expect(node).toHaveClass(`[&:focus]:!flex-none`);',
      errors: [{ messageId: 'layoutClass' }],
    },
  ],
});
