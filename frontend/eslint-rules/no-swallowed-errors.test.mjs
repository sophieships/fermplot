import { RuleTester } from 'eslint';
import tsParser from '@typescript-eslint/parser';
import rule from './no-swallowed-errors.mjs';

const ruleTester = new RuleTester({
  languageOptions: { ecmaVersion: 2022, sourceType: 'module' },
});

ruleTester.run('no-swallowed-errors', rule, {
  valid: [
    {
      code: 'read().catch((error: unknown) => logError(error));',
      languageOptions: { parser: tsParser },
    },
    'try { read(); } catch (error) { logError(error); }',
    'read().catch(function (error) { logError(error); });',
    'try { read(); } catch (error) { throw error; }',
    'try { read(); } catch (error) { throw new Error(`read: ${error}`); }',
    "try { read(); } catch (error) { logError(error); toast.error('Could not read.'); }",
    'try { read(); } catch (error) { setError(getApiErrorMessage(error)); }',
    'try { read(); } catch (error) { setShareError(refusalMessage(error, "Refused.")); }',
    "try { read(); } catch (error) { setState({ busy: false, error: error.message }); }",
    'new Promise((resolve, reject) => { try { start(); } catch (error) { reject(error); } });',
    'read().catch((error) => { toast.error(runWriteErrorMessage(error, "Refused.")); });',
    'function f() { try { read(); } catch (error) { return previewRefusal(statusOf(error), null); } }',
    'read().catch((error) => { onDone(() => { throw error; }); });',
    'read().catch(reportFailure);',
    'read().catch();',
  ],
  invalid: [
    {
      code: "read().catch((error) => toast.error('fixed text'));",
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: "try { read(); } catch (error) { toast.error('fixed text'); }",
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: 'try { read(); } catch { setCopyFailed(true); }',
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: "try { read(); } catch (error) { setStatus('failed'); }",
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: 'try { read(); } catch {}',
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: 'try { read(); } catch (error) { console.error("read failed", error); }',
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: 'try { read(); } catch (error) { setMetrics([]); }',
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: 'read().catch(() => undefined);',
      errors: [{ messageId: 'swallowed' }],
    },
    {
      code: 'read().catch(() => null);',
      errors: [{ messageId: 'swallowed' }],
    },
  ],
});
