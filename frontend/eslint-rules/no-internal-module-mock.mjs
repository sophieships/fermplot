import { relative, sep } from 'node:path';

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

function constantValue(node, scope) {
  for (let current = scope; current; current = current.upper) {
    const variable = current.set.get(node.name);
    if (!variable) continue;
    const [definition] = variable.defs;
    const isConstant = definition?.type === 'Variable' && definition.parent.kind === 'const';
    return isConstant && definition.node.id.type === 'Identifier' ? definition.node.init : null;
  }
  return null;
}

// `vi.mock` takes a string, or `import('...')` for a typed factory.
function specifierOf(argument, scope) {
  let node = argument?.type === 'ImportExpression' ? argument.source : argument;
  if (node?.type === 'Identifier') node = constantValue(node, scope);
  if (node?.type === 'TSAsExpression') node = node.expression;
  if (node?.type === 'Literal' && typeof node.value === 'string')
    return { specifier: node.value, exact: true };
  if (node?.type === 'TemplateLiteral')
    return { specifier: node.quasis[0].value.cooked, exact: node.expressions.length === 0 };
  return null;
}

export default {
  meta: {
    type: 'problem',
    schema: [{ type: 'object', additionalProperties: { type: 'integer', minimum: 1 } }],
    messages: {
      internalMock:
        "Do not mock '{{specifier}}': the test stops exercising it. Answer requests with stubApiFetch " +
        "from '@/__tests__/fetch-stub', and set the signed-in user with TestAuthProvider or " +
        "renderApp from '@/__tests__/test-app'.",
      staleAllowance:
        'internal-mock-allowlist.txt allows {{allowed}} internal mocks here but {{count}} remain. ' +
        'Lower the count, or delete the line at 0.',
    },
  },
  create(context) {
    const path = relative(context.cwd, context.filename).split(sep).join('/');
    const allowlist = context.options[0] ?? {};
    const allowed = Object.hasOwn(allowlist, path) ? allowlist[path] : 0;
    const mocks = [];
    return {
      'CallExpression[callee.type="MemberExpression"]'(node) {
        const { object } = node.callee;
        if (object.type !== 'Identifier' || !['vi', 'vitest'].includes(object.name)) return;
        if (!['mock', 'doMock'].includes(memberName(node.callee))) return;

        const found = specifierOf(node.arguments[0], context.sourceCode.getScope(node));
        if (!found || !/^(?:@\/|\.\.?\/)/.test(found.specifier)) return;
        if (found.exact && canvasModules.has(found.specifier)) return;
        mocks.push({ node, specifier: found.specifier });
      },
      'Program:exit'(node) {
        const count = mocks.length;
        for (const { node: mock, specifier } of mocks.slice(allowed))
          context.report({ node: mock, messageId: 'internalMock', data: { specifier } });
        if (count < allowed)
          context.report({ node, messageId: 'staleAllowance', data: { allowed, count } });
      },
    };
  },
};
