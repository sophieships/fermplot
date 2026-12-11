const responsiveVariant =
  /^(?:(?:min-|max-)?(?:sm|md|lg|xl|2xl)|(?:min|max)-\[.+\]|print|portrait|landscape)$/;
const layoutUtilities = [
  /^(?:block|inline|inline-block|flex|inline-flex|grid|inline-grid|table|contents|hidden|visible|invisible)$/,
  /^(?:static|fixed|absolute|relative|sticky|truncate|tabular-nums|text-(?:left|center|right|justify|start|end))$/,
  /^(?:(?:min-|max-)?[wh]|size|aspect|overflow|overscroll|whitespace|wrap|break|table)-/,
  /^(?:flex|shrink|grow|basis|grid|auto-(?:cols|rows)|col|row|gap|items|justify|place|self)-/,
  /^-?(?:space-[xy]|inset|top|right|bottom|left|z|[mp][trblxyse]?)-/,
  /^\[(?:display|position|(?:min-|max-)?(?:width|height)|overflow(?:-[\w-]+)?|(?:grid|flex)(?:-[\w-]+)?|gap|(?:margin|padding)(?:-[\w-]+)?):/,
];

function isLayoutClass(token) {
  const variants = token.match(/(?:\[[^\]]*\]|[^:[\]])+/g) ?? [];
  const utility = variants.pop()?.replace(/^!|!$/g, '') ?? '';
  return (
    variants.some((variant) => responsiveVariant.test(variant)) ||
    layoutUtilities.some((pattern) => pattern.test(utility))
  );
}

function literalText(node) {
  if (node.type === 'Literal' && typeof node.value === 'string') return node.value;
  if (node.type === 'TemplateLiteral' && node.expressions.length === 0) {
    return node.quasis[0].value.cooked;
  }
}

export default {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      layoutClass: 'Verify layout in a browser. Use Vitest for rendered content, state, and behavior.',
    },
  },
  create(context) {
    return {
      'CallExpression[callee.type="MemberExpression"]'(node) {
        const { computed, property } = node.callee;
        if ((computed ? property.value : property.name) !== 'toHaveClass') return;

        for (const argument of node.arguments) {
          const classes = literalText(argument)?.split(/\s+/);
          if (classes?.some(isLayoutClass)) {
            context.report({ node: argument, messageId: 'layoutClass' });
          }
        }
      },
    };
  },
};
