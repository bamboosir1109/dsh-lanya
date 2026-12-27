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

// A dedicated browser or emulator is *not* the Windows foreground. Give
// OpenSky only observed, already permission-filtered rectangles, never any
// screen text, raw user messages, arbitrary pointer actions or device IDs.
function surfaceMap(load, {size, boxes}) {
  const {controlMap, hit} = load('./map.js');
  if (!Array.isArray(size) || size.length !== 2 ||
      !size.every(v => Number.isInteger(v) && v > 0 && v <= 16384) ||
      !Array.isArray(boxes) || boxes.length > 64) throw Error();
  const [width, height] = size;
  const controls = boxes.map(([role,x,y,w,h],i) => {
    if (!['link','button'].includes(role) || ![x,y,w,h].every(Number.isFinite)) throw Error();
    return {id:String(i), name:'item ' + i, role, x, y, width:w, height:h};
  });
  const mapped = controlMap({window:'surface', controls}, {x:0,y:0,width,height}, true);
  // Reject ambiguous centers. Map normalized coordinates back to the
  // original screen and check the final integer pixel, including rounding.
  const result = [];
  for (const item of mapped) {
    const px = Math.round(item.x * width / 1000), py = Math.round(item.y * height / 1000);
    if (hit(mapped, item.x, item.y) !== item || hit(mapped, px*1000/width, py*1000/height) !== item)
      continue;
    const c = item.target.control;
    if (px > c.x && py > c.y && px < c.x+c.width && py < c.y+c.height)
      result.push([Number(c.id),px,py]);
  }
  return {points:result};
}

async function main({root, hashes, action, app, target}) {
  if (process.platform !== 'win32' || realpathSync.native(root).toLowerCase() !== resolve(root).toLowerCase())
    throw Error();
  const load = createRequire(join(root, 'kit.cjs'));
  for (const name of ['windows-apps.js', 'windows.js', 'map.js']) {
    const file = join(root, name);
    if (realpathSync.native(file).toLowerCase() !== file.toLowerCase() ||
        digest(readFileSync(file)) !== hashes[name]) throw Error();
  }
  if (action === 'map') return surfaceMap(load, target);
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
  const windows = load('./windows.js');
  // Reuse a read-only worker within one click, never across grants. The
  // actual invocation still uses OpenSky's independent point-bound check.
  const names = action === 'press' ? windows.createKeys(undefined, 12000) : undefined;
  const adapter = windows.createAdapter(undefined, {timeout: 9500, names});
  try {
    const view = await adapter.snapshot({named: true, signal: AbortSignal.timeout(9500)});
    if (!view || !await ask()) throw Error();
    if (action === 'observe') return {view};
    if (view.truncated || target.window !== view.window ||
        !view.controls.some(c => c.role === 'button' && JSON.stringify(c) === JSON.stringify(target.control)))
      return {pressed: false};
    // OpenSky performs a point-bound re-read and asks for one last grant before Invoke.
    const value = await adapter.press({...target, check: ask});
    if (value !== true) return {pressed: false};
    try {
      if (await ask()) {
        const fresh = await adapter.snapshot({named: true, signal: AbortSignal.timeout(4800)});
        if (fresh && !fresh.truncated && fresh.window === view.window && await ask())
          return {pressed: true, after: {view: fresh}};
      }
    } catch { /* The button has already been invoked. Do not retry it. */ }
    return {pressed: true, after: null};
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
