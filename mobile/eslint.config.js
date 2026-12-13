const { defineConfig } = require('eslint/config');
const expo = require('eslint-config-expo/flat');
module.exports = defineConfig([expo, { ignores: ['node_modules/**', '.expo/**', 'coverage/**', 'android/**', 'ios/**', '.build-android-check/**', '.tmp-phase12/**'] }]);
