"""An ephemeral Python lab. Experiments get data by value, never a host path or bridge."""
import ast
import base64
import json
import re
from pathlib import Path

from computer_runtime import DRIVER, files, sha, verify_driver
from computer_sky import node, process
from life_state import LifeError, need

LIBRARIES = {"numpy": "numpy", "pandas": "pandas", "matplotlib": "matplotlib", "scipy": "scipy",
             "sympy": "sympy", "sklearn": "scikit-learn", "PIL": "matplotlib"}

# No page bindings, disk mounts or Node runtime in the guest. The only route
# returns lockfile-verified files during boot and is closed before sending data.
WORKER = """
import {loadPyodide} from './pyodide.mjs'
const post = self.postMessage.bind(self)
const boot = async ({packages}) => {
  const py = await loadPyodide({
    indexURL:new URL('.', self.location.href).href, enableRunUntilComplete:false,
    stdout:()=>{}, stderr:()=>{}, env:{MPLBACKEND:'agg',OPENBLAS_NUM_THREADS:'1'},
    jsglobals:Object.freeze(Object.create(null))
  })
  if (packages.length) await py.loadPackage(packages, {checkIntegrity:true})
  self.onmessage = async ({data}) => {
    try {
      py.globals.set('_payload', data)
      const result = py.runPython(WRAPPER)
      post({result})
    } catch (err) { post({fault:String(err).slice(-700)}) }
  }
  post({ready:true})
}
self.onmessage = ({data}) => boot(data).catch(err=>post({boot:String(err).slice(-700)}))
"""

WRAPPER = r"""
import io as _io, json as _json, contextlib as _ctx, base64 as _b64, sys as _sys, traceback as _traceback
def _perform():
    class Buffer(_io.StringIO):
        def write(self,s):
            if self.tell()+len(s)>36000: raise ValueError('Print a shorter result')
            return super().write(s)
    report = {'ok':False,'charts':[]}
    out, err = Buffer(), Buffer()
    body = _json.loads(_payload)
    with _ctx.redirect_stdout(out), _ctx.redirect_stderr(err):
        try:
            import random
            seed = body['seed']
            env = {'inputs': body['inputs'], 'params':body['params'], 'seed':seed, '__name__':'__main__'}
            # loadPackage installs wheels but doesn't import Python modules.
            # Seed even a transitive NumPy dependency before the first trial.
            if body['has_numpy']:
                import numpy as np
                np.random.seed(seed)
                env['rng'] = np.random.default_rng(seed)
            random.seed(seed)
            exec(compile(body['code'],'experiment.py','exec'),env)
            if 'matplotlib.pyplot' in _sys.modules:
                plt = _sys.modules['matplotlib.pyplot']
                for figure in plt.get_fignums()[:3]:
                    raw = _io.BytesIO()
                    plt.figure(figure).savefig(raw,format='png',dpi=112,bbox_inches='tight')
                    if raw.tell()>1024*1024: raise ValueError('Figure too large')
                    report['charts'].append(_b64.b64encode(raw.getvalue()).decode('ascii'))
            report['result']=env.get('result',None)
            if len(_json.dumps(report['result'],allow_nan=False))>48000: raise ValueError('Summarize the result')
            report['ok']=True
        except BaseException as exc:
            report.update(error=''.join(_traceback.format_exception_only(exc))[:1400],result=None,charts=[])
    report.update(stdout=out.getvalue(), stderr=err.getvalue()[-1600:])
    return _json.dumps(report,ensure_ascii=False,allow_nan=False)
_perform()
"""

def packages_for(code):
    need(type(code) is str and 0 < len(code) <= 24000 and "\x00" not in code, "invalid_experiment")
    try:
        tree = ast.parse(code, filename="experiment.py")
    except (ValueError, SyntaxError, RecursionError) as err:
        raise LifeError("invalid_python") from err
    names = set()
    for item in ast.walk(tree):
        if isinstance(item, ast.Import):
            names.update(p.name.split(".")[0] for p in item.names)
        elif isinstance(item, ast.ImportFrom) and item.module:
            names.add(item.module.split(".")[0])
    return sorted({LIBRARIES[k] for k in names & LIBRARIES.keys()})


def decode(value):
    need(isinstance(value, dict) and type(value.get("ok")) is bool and
         isinstance(value.get("charts"), list) and len(value["charts"]) <= 3 and
         type(value.get("stdout")) is str and len(value["stdout"]) <= 36000 and
         type(value.get("stderr")) is str and len(value["stderr"]) <= 1600, "invalid_lab_result")
    metrics = value.get("result")
    need(len(json.dumps(metrics, allow_nan=False)) <= 48000, "invalid_lab_result")
    images = []
    if value["charts"]:
        from androidd import verify_png
        for data in value["charts"]:
            image = base64.b64decode(data, validate=True)
            need(len(image) <= 1024*1024, "invalid_plot")
            verify_png(image)
            images.append(image)
    return dict(ok=value["ok"], result=metrics, stdout=value["stdout"], stderr=value["stderr"],
                error=str(value.get("error", ""))[:1400]), images


def run(root, code, inputs, params, check, *, timeout=35):
    need(0 < timeout <= 35, "invalid_time_limit")
    wanted = packages_for(code)
    seed = params.get("seed", 42)
    need(type(seed) is int and 0 <= seed < 2**32, "invalid_random_seed")
    assets = files(root, wanted)
    has_numpy = any(name.startswith("numpy-") and name.endswith(".whl") for name in assets)
    data = json.dumps(dict(code=code, inputs=inputs, params=params, seed=seed, has_numpy=has_numpy),
                      ensure_ascii=False, allow_nan=False)
    need(len(data.encode()) <= 7 * 1024 * 1024, "experiment_too_large")
    verify_driver(root)
    check()
    worker = "const WRAPPER=" + json.dumps(WRAPPER) + ";\n" + WORKER
    request = dict(root=str(root), driver=DRIVER, assets=assets, worker=worker,
                   packages=wanted, payload=data, timeout=int(timeout*1000))
    value = process([node(), Path(__file__).with_suffix(".mjs")],request,check,timeout + 54)
    report, images = decode(json.loads(value["output"]))
    report.update(seconds=round(value["seconds"], 3), libraries=wanted, code_sha256=sha(code.encode()),
                  random_seed=seed)
    return report, images
