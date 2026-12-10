const DESCRIPTION = [
  'UI copy is a heading and the controls (AGENTS.md, "UI copy"). This rule reports:',
  '(1) a `CardDescription`, `DialogDescription`, `SheetDescription`, `DrawerDescription` or',
  '`FormDescription` element that neither it nor an enclosing element hides with a static',
  '`sr-only` class;',
  '(2) a `p`, `div` or `span` whose static `className` contains `text-muted-foreground` and',
  'that directly follows a heading (`h1`-`h6`, `CardTitle`, `DialogTitle`, `SheetTitle`,',
  '`DrawerTitle`, `AlertTitle`) among its siblings and is visible.',
  '`AlertDialogDescription` is not reported: it states a destructive consequence.',
  'Text that prevents a mistake (a destructive consequence, a format or bound, why a control',
  'is disabled) is suppressed with an eslint-disable comment that says which.',
].join(' ');

const DESCRIPTIONS = new Set([
  'CardDescription',
  'DialogDescription',
  'SheetDescription',
  'DrawerDescription',
  'FormDescription',
]);
const HEADINGS = new Set([
  'h1',
  'h2',
  'h3',
  'h4',
  'h5',
  'h6',
  'CardTitle',
  'DialogTitle',
  'SheetTitle',
  'DrawerTitle',
  'AlertTitle',
]);
const TEXT_TAGS = new Set(['p', 'div', 'span']);

function elementName(opening) {
  return opening.name.type === 'JSXIdentifier' ? opening.name.name : null;
}

function classNameExpression(opening) {
  const attribute = opening.attributes.find(
    (item) => item.type === 'JSXAttribute' && item.name.name === 'className'
  );
  const value = attribute?.value;
  return value?.type === 'JSXExpressionContainer' ? value.expression : value;
}

function staticClassName(expression) {
  if (expression?.type === 'Literal' && typeof expression.value === 'string') {
    return expression.value;
  }
  if (expression?.type === 'TemplateLiteral' && expression.expressions.length === 0) {
    return expression.quasis[0].value.cooked;
  }
  return null;
}

function hasClass(className, token) {
  return className !== null && className.split(/\s+/).includes(token);
}

function hasScreenReaderClass(expression) {
  if (expression?.type === 'TemplateLiteral') {
    return expression.quasis.some(({ value, tail }, index) => {
      const words = (value.cooked ?? '').split(/\s+/);
      if (index > 0) words.shift();
      if (!tail) words.pop();
      return words.includes('sr-only');
    });
  }
  if (
    expression?.type === 'CallExpression' &&
    expression.callee.type === 'Identifier' &&
    (expression.callee.name === 'cn' || expression.callee.name === 'clsx')
  ) {
    return expression.arguments.some(hasScreenReaderClass);
  }
  return hasClass(staticClassName(expression), 'sr-only');
}

function visuallyHidden(node) {
  for (let current = node; current; current = current.parent) {
    if (
      current.type === 'JSXElement' &&
      hasScreenReaderClass(classNameExpression(current.openingElement))
    ) {
      return true;
    }
  }
  return false;
}

function previousElement(node) {
  const siblings = node.parent?.children;
  if (!Array.isArray(siblings)) return null;
  for (let index = siblings.indexOf(node) - 1; index >= 0; index -= 1) {
    const sibling = siblings[index];
    if (sibling.type === 'JSXText' && sibling.value.trim() === '') continue;
    if (
      sibling.type === 'JSXExpressionContainer' &&
      sibling.expression.type === 'JSXEmptyExpression'
    ) {
      continue;
    }
    return sibling.type === 'JSXElement' ? sibling : null;
  }
  return null;
}

export default {
  meta: {
    type: 'problem',
    docs: { description: DESCRIPTION },
    schema: [],
    messages: {
      description:
        '{{name}} renders helper text. Remove it, or make it sr-only when Radix requires a description.',
      subtitle:
        'This muted text is a subtitle under a heading. Remove it unless it prevents a mistake.',
    },
  },
  create(context) {
    return {
      JSXElement(node) {
        const name = elementName(node.openingElement);
        if (name === null) return;
        if (DESCRIPTIONS.has(name)) {
          if (!visuallyHidden(node)) {
            context.report({ node: node.openingElement, messageId: 'description', data: { name } });
          }
          return;
        }
        if (!TEXT_TAGS.has(name)) return;
        const className = staticClassName(classNameExpression(node.openingElement));
        if (!hasClass(className, 'text-muted-foreground') || visuallyHidden(node)) return;
        const previous = previousElement(node);
        if (previous && HEADINGS.has(elementName(previous.openingElement))) {
          context.report({ node: node.openingElement, messageId: 'subtitle' });
        }
      },
    };
  },
};
