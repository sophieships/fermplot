export default {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      direct: "Import { toast } from '@/lib/toast' to keep Sonner out of the startup bundle.",
    },
  },
  create(context) {
    const typeOnly = (node) => node.importKind === 'type' || node.exportKind === 'type';
    function check(node) {
      if (node.source?.value !== 'sonner' || typeOnly(node)) return;
      if (node.specifiers?.length && node.specifiers.every(typeOnly)) return;
      context.report({ node, messageId: 'direct' });
    }
    return {
      ImportDeclaration: check,
      ImportExpression: check,
      ExportNamedDeclaration: check,
      ExportAllDeclaration: check,
    };
  },
};
