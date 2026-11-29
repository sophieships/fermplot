import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const sourceRoot = fileURLToPath(new URL('../src/', import.meta.url));
const configArguments = new Map([
  ['get', 1],
  ['getConditional', 1],
  ['delete', 1],
  ['request', 1],
  ['post', 2],
  ['put', 2],
  ['patch', 2],
  ['upload', 2],
]);

const responseHelpers = new Map([
  [resolve(sourceRoot, 'lib/api/endpoints/experiment-design'), ['readVersionedPage', 2]],
  [resolve(sourceRoot, 'lib/api/endpoints/experiment-actions'), ['versioned', 2]],
  [resolve(sourceRoot, 'lib/api/endpoints/curation'), ['command', 1]],
]);

function memberName(member) {
  if (member.type !== 'MemberExpression') return undefined;
  return member.computed ? member.property.value : member.property.name;
}

function isClientCall(node) {
  return (
    node?.type === 'CallExpression' &&
    configArguments.has(memberName(node.callee)) &&
    node.callee.object.name === 'apiClient'
  );
}

function isRequestConfig(annotation) {
  return annotation?.type === 'TSTypeReference' && annotation.typeName.name === 'RequestConfig';
}

function isSchemaValue(node) {
  return (
    node?.name === 'schema' ||
    node?.name?.endsWith('Schema') ||
    node?.callee?.object?.name === 'z'
  );
}

function isConfigArgument(node) {
  const call = node.parent;
  return isClientCall(call) && call.arguments[configArguments.get(memberName(call.callee))] === node;
}

function isConfigObject(node, sourceCode) {
  if (isConfigArgument(node)) return true;
  const owner = node.parent;
  if (owner.type === 'VariableDeclarator') {
    return (
      isRequestConfig(owner.id.typeAnnotation?.typeAnnotation) ||
      sourceCode.getDeclaredVariables(owner).some((variable) =>
        variable.references.some((reference) => isConfigArgument(reference.identifier))
      )
    );
  }
  if (owner.type === 'ArrowFunctionExpression' || owner.type === 'ReturnStatement') {
    const fn = sourceCode.getScope(node).variableScope.block;
    return isRequestConfig(fn.returnType?.typeAnnotation);
  }
  return false;
}

function bindingFor(identifier, sourceCode) {
  for (let scope = sourceCode.getScope(identifier); scope; scope = scope.upper) {
    const binding = scope.set.get(identifier.name);
    if (binding) return binding;
  }
}

function helperSchemaArgument(node, { filename, sourceCode }) {
  if (node.callee.type !== 'Identifier') return;
  const binding = bindingFor(node.callee, sourceCode);
  const definition = binding?.defs[0];
  let modulePath;
  let name;
  if (definition?.type === 'ImportBinding' && definition.node.type === 'ImportSpecifier') {
    const specifier = definition.parent.source.value;
    if (specifier.startsWith('@/')) modulePath = resolve(sourceRoot, specifier.slice(2));
    else if (specifier.startsWith('.')) modulePath = resolve(dirname(filename), specifier);
    name = definition.node.imported.name ?? definition.node.imported.value;
  } else if (definition?.type === 'FunctionName' && binding.scope.type === 'module') {
    modulePath = filename;
    name = definition.name.name;
  }
  const helper = responseHelpers.get(modulePath?.replace(/\.[jt]s$/, ''));
  if (helper && helper[0] === name) return node.arguments[helper[1]];
}

function parsesClientResponse(node, sourceCode) {
  const method = memberName(node.callee);
  if ((method !== 'parse' && method !== 'safeParse') || !isSchemaValue(node.callee.object)) {
    return false;
  }

  const [value] = node.arguments;
  if (value?.type === 'AwaitExpression') return isClientCall(value.argument);
  if (value?.type !== 'Identifier') return false;

  const callback = sourceCode.getScope(node).variableScope.block;
  const then = callback.parent;
  const returnsParse =
    callback.body === node || (node.parent.type === 'ReturnStatement' && node.parent.argument === node);
  return (
    then?.type === 'CallExpression' &&
    memberName(then.callee) === 'then' &&
    isClientCall(then.callee.object) &&
    then.arguments[0] === callback &&
    returnsParse &&
    callback.params?.[0]?.type === 'Identifier' &&
    bindingFor(value, sourceCode)?.defs[0]?.name === callback.params[0]
  );
}

export default {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      responseSchema: 'Use the generated OpenAPI response type for this endpoint (#1996).',
    },
  },
  create(context) {
    const report = (node) => {
      if (node && node.name !== 'undefined') context.report({ node, messageId: 'responseSchema' });
    };

    return {
      'ObjectExpression > Property'(node) {
        const key = node.computed ? node.key.value : node.key.name ?? node.key.value;
        if (key === 'schema' && isConfigObject(node.parent, context.sourceCode)) report(node.value);
      },
      CallExpression(node) {
        report(helperSchemaArgument(node, context));
        if (parsesClientResponse(node, context.sourceCode)) report(node);
      },
    };
  },
};
