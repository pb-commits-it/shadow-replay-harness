import js from '@eslint/js';
import globals from 'globals';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    ignores: [
      'dist/',
      '.build/',
      'node_modules/',
      'web/public/',
      'web/vendor/',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['web/src/**/*.{ts,tsx}', 'web/test/**/*.ts'],
    languageOptions: { globals: { ...globals.browser } },
    rules: {
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_' },
      ],
      eqeqeq: ['error', 'smart'],
      'no-console': 'error',
    },
  },
  {
    files: ['web/src/**/*.{ts,tsx}'],
    ignores: ['web/src/chrome.tsx', 'web/src/prerender-entry.tsx'],
    rules: {
      'no-restricted-syntax': [
        'error',
        {
          selector: 'JSXAttribute[name.name="dangerouslySetInnerHTML"]',
          message:
            'dangerouslySetInnerHTML is forbidden outside chrome.tsx; render untrusted text via Preact text nodes.',
        },
        {
          selector: 'MemberExpression[property.name="innerHTML"]',
          message: 'innerHTML assignment is forbidden in viewer components.',
        },
        {
          selector: 'MemberExpression[property.name="insertAdjacentHTML"]',
          message: 'insertAdjacentHTML is forbidden in viewer components.',
        },
      ],
    },
  },
  {
    files: ['web/tools/**/*.mjs', 'eslint.config.js', 'vite.config.ts'],
    languageOptions: { globals: { ...globals.node, ...globals.browser } },
  },
);
