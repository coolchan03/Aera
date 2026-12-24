/* Browser edition: answers the web app's requests from Python in this page, and opens and saves company files. */
(() => {
  const PYODIDE = window.AERA_PYODIDE || 'https://cdn.jsdelivr.net/pyodide/v0.28.3/full/';
  const worker = new Worker('worker.js');
  const waiting = new Map();
  let next = 0, unsaved = false;
  const call = (name, ...args) => new Promise((resolve, reject) => {
    const id = ++next; waiting.set(id, { resolve, reject }); worker.postMessage({ id, call: name, args });
  });
  worker.onmessage = ({ data }) => {
    const item = waiting.get(data.id); waiting.delete(data.id);
    if (data.error) item.reject(new Error(data.error)); else item.resolve(data.result);
  };
  const started = call('start', new URL(PYODIDE, location.href).href);

  window.browserFetch = async (url, { method, headers, body }) => {
    if (url.startsWith('/api/companies?')) return { ok: true, status: 200, text: async () => '[]' };
    await started;
    const reply = JSON.parse(await call('request', method, url, JSON.stringify(headers), body ?? null));
    const ok = reply.status < 300;
    if (ok && method === 'POST' && !/login|logout|preview|advice|ask/.test(url)) unsaved = true;
    return { ok, status: reply.status, text: async () => reply.body };
  };
  window.addEventListener('beforeunload', e => { if (unsaved) e.preventDefault(); });

  document.addEventListener('DOMContentLoaded', () => {
    const $ = id => document.getElementById(id);
    const panel = document.createElement('div');
    panel.id = 'start';
    panel.innerHTML = `<div class="panel" role="dialog" aria-labelledby="start-title">
      <h2 id="start-title">Aera in your browser</h2>
      <p class="note">Your file stays on this device: nothing is uploaded. Download it when you finish,
      or your changes are lost when you close this page. This edition is new: keep your original file.</p>
      <p id="start-status" role="status">Loading Aera. The first time takes a little while...</p>
      <fieldset id="start-choices" disabled>
        <p><button type="button" class="primary" id="start-example">Open the example company</button></p>
        <label for="start-name">New company name</label>
        <div class="row"><div><input id="start-name" autocomplete="off"></div><button type="button" id="start-new">Create company</button></div>
        <label for="start-file">Or open your own company file (.aera)</label>
        <input id="start-file" type="file" accept=".aera">
      </fieldset></div>`;
    document.body.appendChild(panel);
    const status = text => { $('start-status').textContent = text; };

    async function open(working, name, ...args) {
      $('start-choices').disabled = true; status(working);
      try {
        const file = JSON.parse(await call(name, ...args));
        panel.remove();
        state.path = file.path; state.company = file.name;
        if (file.sign_in) {
          const option = document.createElement('option'); option.value = file.path; option.textContent = file.name;
          $('company').replaceChildren(option); msg('This file has user accounts. Sign in with one of them.');
        } else {
          state.token = file.token; state.user = file.user; await openCompany();
        }
      } catch (error) {
        status(error.message); $('start-choices').disabled = false;
      }
    }
    async function download() {
      try {
        const bytes = await call('download');
        const link = document.createElement('a');
        link.href = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
        link.download = (state.company || 'Company') + '.aera';
        link.click(); URL.revokeObjectURL(link.href); unsaved = false;
      } catch (error) { toast(error.message); }
    }

    $('start-example').onclick = () => open('Building the example company...', 'example');
    $('start-new').onclick = () => open('Creating the company...', 'new', $('start-name').value);
    $('start-file').onchange = async e => {
      const file = e.target.files[0];
      if (file) await open('Opening ' + file.name + '...', 'upload', file.name, new Uint8Array(await file.arrayBuffer()));
    };
    const header = document.querySelector('header');
    for (const [id, text, run] of [['download-file', 'Download file', download],
      ['close-file', 'Close file', () => location.reload()]]) {
      const button = document.createElement('button');
      button.id = id; button.type = 'button'; button.textContent = text; button.onclick = run;
      header.appendChild(button);
    }
    started.then(() => { status('Ready.'); $('start-choices').disabled = false; },
      error => status('Aera could not start: ' + error.message));
  });
})();
