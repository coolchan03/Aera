/* Runs Aera's Python in a background thread. Nothing leaves this page: the only downloads are the runtime itself. */
let ready;
async function start(base) {
  importScripts(base + 'pyodide.js');
  const py = await loadPyodide({ indexURL: base });
  await py.loadPackage(['sqlite3', 'ssl', 'pillow', 'cryptography', 'charset-normalizer']);
  const app = await (await fetch('app.zip')).arrayBuffer();
  py.unpackArchive(app, 'zip', { extractDir: '/app' });
  py.runPython("import sys\nsys.path.insert(0, '/app')\nfrom aera.browser import Browser\nbrowser = Browser('/work')");
  return py.globals.get('browser');
}
onmessage = async ({ data }) => {
  const { id, call, args } = data;
  try {
    if (call === 'start') { ready = start(args[0]); await ready; postMessage({ id, result: true }); return; }
    const browser = await ready;
    let result = browser[call](...args);
    if (call === 'download' || call === 'snapshot') { const bytes = result.toJs(); result.destroy(); result = bytes; }
    postMessage({ id, result });
  } catch (error) {
    const lines = String(error && error.message || error).trim().split('\n');
    postMessage({ id, error: lines[lines.length - 1].replace(/^[\w.]*(Error|Exception): /, '') });
  }
};
