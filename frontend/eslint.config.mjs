import vue from 'eslint-plugin-vue'

export default [
  { ignores: ['**/dist/**', '**/coverage/**'] },
  ...vue.configs['flat/base'],
  {
    files: ['**/*.{vue,js,jsx,cjs,mjs}'],
    languageOptions: { ecmaVersion: 'latest' },
    rules: {
      'no-unreachable': 'error',
      'no-dupe-args': 'error',
      'vue/valid-template-root': 'error',
      'vue/valid-v-for': 'error',
      'vue/valid-v-if': 'error',
    },
  },
]
