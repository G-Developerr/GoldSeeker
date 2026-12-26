// Python's own work done before the phone needs it: every .py of these archives becomes ready bytecode, made by the
// same Python that will read it. The app opens more than twice as fast. The same files give the same bytes.
//
//     node phone/ready.mjs <folder of the engine> <archive>=<where the engine unpacks it> …
import { readFileSync, writeFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [folder, ...archives] = process.argv.slice(2);
const { loadPyodide } = await import(pathToFileURL(`${folder}/pyodide.mjs`));
const py = await loadPyodide({ indexURL: `${folder}/` });
py.runPython(`
import io, marshal, zipfile
from importlib.util import MAGIC_NUMBER

def ready(archive, root):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(archive)) as z, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as w:
        for i in z.infolist():
            if i.is_dir():
                continue
            name, body = i.filename, z.read(i)
            if name.endswith(".py"):
                code = compile(body, f"{root}/{name}", "exec", dont_inherit=True, optimize=0)
                # "never compared with a source", which is not there: importlib's own form for that
                name, body = f"{name}c", MAGIC_NUMBER + (1).to_bytes(4, "little") + bytes(8) + marshal.dumps(code)
            w.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), body, zipfile.ZIP_DEFLATED)
    return out.getvalue()
`);
const ready = py.globals.get("ready");
const made = archives.map((a) => {
  const at = a.lastIndexOf("=");
  const file = a.slice(0, at);
  return [file, ready(py.toPy(new Uint8Array(readFileSync(file))), a.slice(at + 1)).toJs()];
});
for (const [file, bytes] of made) writeFileSync(file, bytes); // at the end: the engine may be reading them
process.exit(0); // it would wait for the engine's own clock
