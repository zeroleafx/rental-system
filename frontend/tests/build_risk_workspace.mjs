// R13: compile the real RiskWorkspace and its CSS through the locked Vite
// production pipeline, using only the controlled browser-test entry. Never
// publish this fixture or modify the application's default build/configuration.
import assert from 'node:assert/strict';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';

const root = fileURLToPath(new URL('../', import.meta.url));
const entry = resolve(root, 'tests/risk_workspace_browser.html');
const normalize = (path) => path.replaceAll('\\', '/');
const result = await build({
  root,
  configFile: false,
  mode: 'production',
  publicDir: false,
  base: './',
  build: {
    write: false,
    emptyOutDir: false,
    rolldownOptions: { input: entry },
  },
});

const outputs = (Array.isArray(result) ? result : [result]).flatMap((item) => {
  assert.ok(Array.isArray(item?.output), 'Expected a completed Vite build');
  return item.output;
});
const chunks = outputs.filter((item) => item.type === 'chunk');
const assets = outputs.filter((item) => item.type === 'asset');
const moduleIds = new Set(chunks.flatMap((chunk) => Object.keys(chunk.modules).map(normalize)));
for (const path of [
  'src/pages/risks/RiskManagementPage.js',
  'src/services/risksApi.js',
  'src/utils/riskFormatters.js',
]) {
  assert.ok(moduleIds.has(normalize(resolve(root, path))), `Risk bundle is missing ${path}`);
}
assert.ok(chunks.some((chunk) => chunk.isEntry && chunk.code.length > 0), 'Missing compiled JS entry');
assert.ok(assets.some((asset) => asset.fileName === 'tests/risk_workspace_browser.html'), 'Missing compiled test HTML');
assert.ok(assets.some((asset) => asset.fileName.endsWith('.css') && (typeof asset.source === 'string' ? asset.source : new TextDecoder().decode(asset.source)).includes('.risks-workspace')), 'Missing Risk CSS');
assert.ok(!moduleIds.has(normalize(resolve(root, 'src/main.jsx'))), 'Unexpected production application entry');
assert.ok(!moduleIds.has(normalize(resolve(root, 'src/risks-preview/fixtures.js'))), 'Unexpected preview fixture');
console.log('R13 PASS: RiskWorkspace, API, formatters, CSS and test HTML compiled; no output written.');
