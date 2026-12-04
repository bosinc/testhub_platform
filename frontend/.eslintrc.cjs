// The project uses Vue SFCs and ES modules; ESLint's ES5 default cannot parse them.
module.exports = {
  root: true,
  env: { browser: true, node: true, es2022: true },
  parser: 'vue-eslint-parser',
  parserOptions: {
    ecmaVersion: 'latest', sourceType: 'module',
  },
  plugins: ['vue'],
  rules: {
    'no-unreachable': 'error',
    'no-dupe-args': 'error',
    'vue/valid-template-root': 'error',
    'vue/valid-v-for': 'error',
    'vue/valid-v-if': 'error',
  },
}
