const configArguments = new Map([
  ['get', 1],
  ['getConditional', 1],
  ['delete', 1],
  ['post', 2],
  ['put', 2],
  ['patch', 2],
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
        const name = node.callee.name;
        let schemaArgument;
        if (
          name === 'readVersionedPage' ||
          (name === 'versioned' && context.filename.endsWith('/endpoints/experiment-actions.ts'))
        ) {
          schemaArgument = node.arguments[2];
        } else if (name === 'command' && context.filename.endsWith('/endpoints/curation.ts')) {
          schemaArgument = node.arguments[1];
        }
        if (isSchemaValue(schemaArgument)) report(schemaArgument);

        if (memberName(node.callee) !== 'then' || !isClientCall(node.callee.object)) return;
        const [callback] = node.arguments;
        if (callback?.type !== 'ArrowFunctionExpression' || callback.params[0]?.type !== 'Identifier') {
          return;
        }
        const { body } = callback;
        if (body.type !== 'CallExpression' || memberName(body.callee) !== 'parse') return;
        if (
          isSchemaValue(body.callee.object) &&
          body.arguments[0]?.name === callback.params[0].name
        ) {
          report(body);
        }
      },
    };
  },
};
