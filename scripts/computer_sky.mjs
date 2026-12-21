// One request per process. Only the verified OpenSky Windows adapter is loaded.
// Neither a renderer nor model input chooses a module, executable, argv or script.
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import { readFileSync, realpathSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { EventEmitter } from 'node:events';
import { join, resolve } from 'node:path';

const lines = createInterface({input: process.stdin, terminal: false});
const input = lines[Symbol.asyncIterator]();
const send = data => process.stdout.write(JSON.stringify(data) + '\n');
const ask = async () => {
  send({guard: true});
  return (await input.next()).value === 'continue';
};
const digest = data => createHash('sha256').update(data).digest('hex');

async function main({root, hashes, action, app, target}) {
  if (process.platform !== 'win32' || realpathSync.native(root).toLowerCase() !== resolve(root).toLowerCase())
    throw Error();
  const load = createRequire(join(root, 'kit.cjs'));
  for (const name of ['windows-apps.js', 'windows.js', 'map.js']) {
    const file = join(root, name);
    if (realpathSync.native(file).toLowerCase() !== file.toLowerCase() ||
        digest(readFileSync(file)) !== hashes[name]) throw Error();
  }
  if (action === 'check') {
    const adapter = load('./windows.js').createAdapter();
    const apps = load('./windows-apps.js').windowsApps;
    return {opensky: typeof adapter.snapshot === 'function' && typeof adapter.press === 'function' &&
      apps.includes('word') && apps.includes('excel')};
  }
  if (action === 'locate' && ['word','excel'].includes(app)) {
    // Use the upstream resolver without opening a second, visible office window.
    // The caller will bind its own COM instance to the returned installation.
    let binary;
    const selected = await load('./windows-apps.js').openWindowsApp(app, {
      run(file, args, options) {
        if (args.length || options.shell !== false) throw Error();
        binary = file;
        const child = new EventEmitter();
        child.unref = () => {};
        queueMicrotask(() => child.emit('spawn'));
        return child;
      }
    });
    if (selected !== (app === 'word' ? 'WINWORD.EXE' : 'EXCEL.EXE')) throw Error();
    return {binary};
  }
  if (!['observe','press'].includes(action) || !await ask()) throw Error();
  const adapter = load('./windows.js').createAdapter(undefined, {timeout: 9500});
  try {
    const view = await adapter.snapshot({named: true});
    if (!view || !await ask()) throw Error();
    if (action === 'observe') return {view};
    if (view.truncated || target.window !== view.window ||
        !view.controls.some(c => c.role === 'button' && JSON.stringify(c) === JSON.stringify(target.control)))
      return {pressed: false};
    // OpenSky performs a point-bound re-read and asks for one last grant before Invoke.
    const value = await adapter.press({...target, check: ask});
    return {pressed: value === true};
  } finally {
    adapter.close();
  }
}

try {
  send({result: await main(JSON.parse((await input.next()).value))});
} catch {
  send({error: 'opensky_unavailable'});
} finally {
  lines.close();
  process.stdin.destroy();
}
