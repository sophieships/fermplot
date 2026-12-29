// happy-dom cannot paint a canvas, so a test may replace these three and nothing else.
const canvasModules = new Set([
  '@/components/charts/echart',
  '@/components/charts/metric-panel',
  '@/features/artifacts/components/artifact-chart-canvas',
]);

function memberName({ computed, property }) {
  if (!computed) return property.name;
  return property.type === 'Literal' ? property.value : undefined;
}

// `vi.mock` takes a string, or `import('...')` for a typed factory.
function specifierOf(argument) {
  const node = argument?.type === 'ImportExpression' ? argument.source : argument;
  if (node?.type === 'Literal' && typeof node.value === 'string') return node.value;
  if (node?.type === 'TemplateLiteral') return node.quasis[0].value.cooked;
}

export default {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      internalMock:
        "Do not mock '{{specifier}}': the test stops exercising it. Answer requests with stubApiFetch " +
        "from '@/__tests__/fetch-stub', and set the signed-in user with TestAuthProvider or " +
        "renderApp from '@/__tests__/test-app'.",
    },
  },
  create(context) {
    return {
      'CallExpression[callee.type="MemberExpression"]'(node) {
        const { object } = node.callee;
        if (object.type !== 'Identifier' || !['vi', 'vitest'].includes(object.name)) return;
        if (!['mock', 'doMock'].includes(memberName(node.callee))) return;

        const specifier = specifierOf(node.arguments[0]);
        if (!specifier || !/^(?:@\/|\.\.?\/)/.test(specifier)) return;
        if (canvasModules.has(specifier)) return;
        context.report({ node, messageId: 'internalMock', data: { specifier } });
      },
    };
  },
};
