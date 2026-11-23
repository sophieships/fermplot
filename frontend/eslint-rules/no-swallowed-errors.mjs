const DESCRIPTION = [
  'A catch clause, or the function passed to `.catch()`, must read its error parameter',
  'and report the failure. One of these, anywhere in the handler body including nested',
  'functions, satisfies the rule:',
  '(1) a `throw` statement;',
  '(2) a call to `reject`, which settles the surrounding promise with the failure;',
  '(3) a call to `logError`, `toast.error`, `getApiErrorMessage`, `runWriteErrorMessage`,',
  '`refusalMessage` or `previewRefusal`, as a bare identifier or as the property of a member call;',
  '(4) a call to an error-state setter, an identifier or member property matching',
  '/^set([A-Z][A-Za-z0-9]*)?(Error|Errors|Failure|Failed|Refusal)$/ — `setError`,',
  '`setShareError`, `setCopyFailed`;',
  '(5) a call carrying a failure marker: the string `error`, `failed`, `unavailable` or',
  '`refused`, or an object literal with an `error`, `failure` or `refusal` property, at any',
  'depth of an argument — `setStatus("failed")`, `setState({ error: message })`.',
  'A call to `console.*` never satisfies the rule, whatever it is passed, and',
  'a `.catch()` whose argument is not a function literal is not checked.',
].join(' ');

const MESSAGE_HELPERS = new Set([
  'getApiErrorMessage',
  'runWriteErrorMessage',
  'refusalMessage',
  'previewRefusal',
  'logError',
]);
const ERROR_SETTER = /^set([A-Z][A-Za-z0-9]*)?(Error|Errors|Failure|Failed|Refusal)$/;
const FAILURE_WORDS = new Set(['error', 'failed', 'unavailable', 'refused']);
const FAILURE_PROPERTIES = new Set(['error', 'failure', 'refusal']);

function calleeName(node) {
  if (node.callee.type === 'Identifier') return node.callee.name;
  if (node.callee.type !== 'MemberExpression' || node.callee.computed) return null;
  return node.callee.property.type === 'Identifier' ? node.callee.property.name : null;
}

function isLoggingCall(node) {
  return (
    node.callee.type === 'MemberExpression' &&
    node.callee.object.type === 'Identifier' &&
    node.callee.object.name === 'console'
  );
}

function isToastError(node) {
  return (
    node.callee.type === 'MemberExpression' &&
    !node.callee.computed &&
    node.callee.object.type === 'Identifier' &&
    node.callee.object.name === 'toast' &&
    node.callee.property.type === 'Identifier' &&
    node.callee.property.name === 'error'
  );
}

function marksFailure(node) {
  if (!node || typeof node.type !== 'string') return false;
  if (node.type === 'Literal' && typeof node.value === 'string') {
    return FAILURE_WORDS.has(node.value.toLowerCase());
  }
  if (node.type === 'Property' && !node.computed) {
    const key = node.key.type === 'Identifier' ? node.key.name : node.key.value;
    if (typeof key === 'string' && FAILURE_PROPERTIES.has(key)) return true;
  }
  for (const key of Object.keys(node)) {
    if (key === 'parent') continue;
    const value = node[key];
    if (Array.isArray(value)) {
      if (value.some((child) => marksFailure(child))) return true;
    } else if (marksFailure(value)) {
      return true;
    }
  }
  return false;
}

function isSurfacingCall(node) {
  if (isLoggingCall(node)) return false;
  if (isToastError(node)) return true;
  const name = calleeName(node);
  if (name !== null && (MESSAGE_HELPERS.has(name) || ERROR_SETTER.test(name) || name === 'reject')) {
    return true;
  }
  return node.arguments.some((argument) => marksFailure(argument));
}

function handlesFailure(node) {
  if (!node || typeof node.type !== 'string') return false;
  if (node.type === 'ThrowStatement') return true;
  if (node.type === 'CallExpression' && isSurfacingCall(node)) return true;
  for (const key of Object.keys(node)) {
    if (key === 'parent') continue;
    const value = node[key];
    if (Array.isArray(value)) {
      if (value.some((child) => handlesFailure(child))) return true;
    } else if (handlesFailure(value)) {
      return true;
    }
  }
  return false;
}

export default {
  meta: {
    type: 'problem',
    docs: { description: DESCRIPTION },
    schema: [],
    messages: {
      swallowed:
        'This handler swallows the failure. Read the error parameter and rethrow it, report it with logError, or show it with toast.error, getApiErrorMessage, runWriteErrorMessage, refusalMessage or an error-state setter.',
    },
  },
  create(context) {
    return {
      CatchClause(node) {
        const readsError = context.sourceCode.getDeclaredVariables(node).some(
          (variable) => variable.references.some((reference) => reference.isRead())
        );
        if (readsError && handlesFailure(node.body)) return;
        context.report({ node, messageId: 'swallowed' });
      },
      CallExpression(node) {
        const callee = node.callee;
        if (callee.type !== 'MemberExpression' || callee.computed) return;
        if (callee.property.type !== 'Identifier' || callee.property.name !== 'catch') return;
        const handler = node.arguments[0];
        if (!handler) return;
        if (handler.type !== 'ArrowFunctionExpression' && handler.type !== 'FunctionExpression') {
          return;
        }
        const readsError = context.sourceCode.getDeclaredVariables(handler).some(
          (variable) => variable.defs.some((definition) =>
            definition.type === 'Parameter' &&
            definition.name.range[0] >= handler.params[0].range[0] &&
            definition.name.range[1] <= handler.params[0].range[1]
          ) && variable.references.some((reference) => reference.isRead())
        );
        if (readsError && handlesFailure(handler.body)) return;
        context.report({ node: handler, messageId: 'swallowed' });
      },
    };
  },
};
