// happy-dom cannot paint a canvas, so a test may replace these three and nothing else.
const canvasModules = new Set([
  '@/components/charts/echart',
  '@/components/charts/metric-panel',
  '@/features/artifacts/components/artifact-chart-canvas',
]);

// Vite resolves `/src/...` from the project root, to the same module as `@/...`.
const isInternal = (specifier) => /^(?:@\/|\.\.?\/|\/src(?:\/|$))/.test(specifier);

function memberName({ computed, property }) {
  if (!computed) return property.name;
  return property.type === 'Literal' ? property.value : undefined;
}

function definitionOf(node, scope) {
  for (let current = scope; current; current = current.upper) {
    const variable = current.set.get(node.name);
    if (variable) return variable.defs[0];
  }
  return undefined;
}

const viNames = ['vi', 'vitest'];

// `vi` under any name it is imported by, or as a member of a namespace import.
function isVi(node, scope) {
  if (node.type === 'MemberExpression') {
    if (node.object.type !== 'Identifier' || !viNames.includes(memberName(node))) return false;
    const definition = definitionOf(node.object, scope);
    return (
      definition?.node.type === 'ImportNamespaceSpecifier' &&
      definition.parent.source.value === 'vitest'
    );
  }
  if (node.type !== 'Identifier') return false;
  const definition = definitionOf(node, scope);
  if (definition?.type !== 'ImportBinding') return viNames.includes(node.name);
  const { imported } = definition.node;
  return (
    definition.parent.source.value === 'vitest' &&
    viNames.includes(imported?.name ?? imported?.value)
  );
}

function callsVi({ callee }, scope, methods) {
  return (
    callee.type === 'MemberExpression' &&
    methods.includes(memberName(callee)) &&
    isVi(callee.object, scope)
  );
}

function constantValue(definition) {
  const isConstant = definition?.type === 'Variable' && definition.parent.kind === 'const';
  return isConstant ? definition.node.init : null;
}

// `vi.mock` takes a string, or `import('...')` for a typed factory.
function specifierOf(argument, scope) {
  let node = argument?.type === 'ImportExpression' ? argument.source : argument;
  if (node?.type === 'Identifier') node = constantValue(definitionOf(node, scope));
  if (node?.type === 'TSAsExpression') node = node.expression;
  if (node?.type === 'Literal' && typeof node.value === 'string')
    return { specifier: node.value, exact: true };
  if (node?.type === 'TemplateLiteral')
    return { specifier: node.quasis[0].value.cooked, exact: node.expressions.length === 0 };
  return null;
}

// The module a spied object came from, through members, constants, `new` and dynamic imports.
function originOf(node, scope) {
  switch (node?.type) {
    case 'Identifier': {
      const definition = definitionOf(node, scope);
      if (definition?.type === 'ImportBinding') return definition.parent.source.value;
      const value = constantValue(definition);
      // `const a = a.b` names itself, so only a value written before this use is followed.
      return value && value.range[1] <= node.range[0] ? originOf(value, scope) : null;
    }
    case 'MemberExpression':
      return originOf(node.object, scope);
    case 'NewExpression':
      return originOf(node.callee, scope);
    case 'AwaitExpression':
      return originOf(node.argument, scope);
    case 'ChainExpression':
    case 'TSAsExpression':
    case 'TSNonNullExpression':
    case 'TSSatisfiesExpression':
      return originOf(node.expression, scope);
    case 'ImportExpression':
      return specifierOf(node, scope)?.specifier ?? null;
    case 'CallExpression': {
      const [argument] = node.arguments;
      if (callsVi(node, scope, ['mocked'])) return originOf(argument, scope);
      if (!callsVi(node, scope, ['importActual', 'importMock'])) return null;
      return specifierOf(argument, scope)?.specifier ?? null;
    }
    default:
      return null;
  }
}

const remedy =
  "Answer requests with stubApiFetch from '@/__tests__/fetch-stub', and set the signed-in user " +
  "with TestAuthProvider or renderApp from '@/__tests__/test-app'.";

export default {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      internalMock: `Do not mock '{{specifier}}': the test stops exercising it. ${remedy}`,
      internalSpy: `Do not spy on '{{specifier}}': assert what the page shows or sends. ${remedy}`,
    },
  },
  create(context) {
    return {
      CallExpression(node) {
        const scope = context.sourceCode.getScope(node);
        if (callsVi(node, scope, ['spyOn'])) {
          const specifier = originOf(node.arguments[0], scope);
          if (specifier && isInternal(specifier))
            context.report({ node, messageId: 'internalSpy', data: { specifier } });
        } else if (callsVi(node, scope, ['mock', 'doMock'])) {
          const found = specifierOf(node.arguments[0], scope);
          if (!found || !isInternal(found.specifier)) return;
          if (found.exact && canvasModules.has(found.specifier)) return;
          const { specifier } = found;
          context.report({ node, messageId: 'internalMock', data: { specifier } });
        }
      },
    };
  },
};
