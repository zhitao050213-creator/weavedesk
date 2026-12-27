// Link the actual browser entry without starting a server or executing DOM code.
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { SourceTextModule } from 'node:vm';

const web = new URL('../app/web/', import.meta.url);
const html = await readFile(new URL('index.html', web), 'utf8');
assert.match(html, /<script type="module" src="\/app\.js[?"]/);
const modules = new Map();
for (const name of await readdir(web)) {
  if (!name.endsWith('.js')) continue;
  const source = await readFile(new URL(name, web), 'utf8');
  modules.set('./' + name, new SourceTextModule(source, { identifier: name }));
}
const entry = modules.get('./app.js');
await entry.link(name => modules.get(name));
const visited = new Set();
function visit(mod, parents) {
  assert.ok(!parents.includes(mod), 'Circular import at ' + mod.identifier);
  if (visited.has(mod)) return;
  visited.add(mod);
  for (const dep of mod.dependencySpecifiers) visit(modules.get(dep), [...parents, mod]);
}
visit(entry, []);
assert.equal(visited.size, modules.size, 'Unreachable browser module');

// A late response from a previous conversation must not repaint the new view.
const views = modules.get('./views.js');
await views.evaluate();
const { state } = modules.get('./state.js').namespace;
const rendered = [];
views.namespace.bindViews(data => rendered.push(data), data => rendered.push(data));
state.view = 'project';
state.activeProjectId = 'fiction';
globalThis.fetch = async () => ({ ok: true, json: async () => ({ active_session_id: 'old' }) });
const late = views.namespace.loadProjectDetail();
state.debugMessages = [];
await late;
assert.equal(rendered.length, 0);
await views.namespace.loadProjectDetail();
assert.equal(rendered.length, 1);
assert.equal(state.activeSessionId, 'old');
console.log(modules.size + ' modules linked, view refresh checks passed');
