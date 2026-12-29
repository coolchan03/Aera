/* Browser edition: answers the web app's requests from Python in this page, and opens, autosaves and saves company files.
   Nothing leaves this page except the download of the runtime itself. Browser storage is a recovery copy, not a backup. */
(() => {
  const PYODIDE = window.AERA_PYODIDE || 'https://cdn.jsdelivr.net/pyodide/v0.28.3/full/';
  const worker = new Worker('worker.js');
  const phone = window.AeraAndroid || null; // the Android app: this page and Python are inside it
  const waiting = new Map();
  let next = 0, unsaved = false, companyOpen = false, fileHandle = null, autosaveTimer = 0, savedNote = '';
  const call = (name, ...args) => new Promise((resolve, reject) => {
    const id = ++next; waiting.set(id, { resolve, reject }); worker.postMessage({ id, call: name, args });
  });
  worker.onmessage = ({ data }) => {
    const item = waiting.get(data.id); waiting.delete(data.id);
    if (data.error) item.reject(new Error(data.error)); else item.resolve(data.result);
  };
  const started = call('start', new URL(PYODIDE, location.href).href);
  const bytesOf = raw => raw instanceof Uint8Array ? raw : new Uint8Array(raw);
  const clock = () => { try { return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); } catch (e) { return ''; } };

  /* Recovery copy and the chosen file handle live in IndexedDB on this device. */
  const DB = 'aera-browser', STORE = 'state';
  const idb = () => new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  async function idbGet(key) {
    try {
      const db = await idb();
      return await new Promise((resolve, reject) => {
        const get = db.transaction(STORE, 'readonly').objectStore(STORE).get(key);
        get.onsuccess = () => resolve(get.result); get.onerror = () => reject(get.error);
      });
    } catch (e) { return null; }
  }
  async function idbPut(key, value) {
    try {
      const db = await idb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, 'readwrite');
        tx.objectStore(STORE).put(value, key);
        tx.oncomplete = () => resolve(); tx.onerror = () => reject(tx.error);
      });
      return true;
    } catch (e) { return false; }
  }
  async function idbDelete(key) {
    try {
      const db = await idb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE, 'readwrite');
        tx.objectStore(STORE).delete(key);
        tx.oncomplete = () => resolve(); tx.onerror = () => reject(tx.error);
      });
    } catch (e) {}
  }

  function setChip(text, tone, title) {
    const el = document.getElementById('save-state');
    if (!el) return;
    el.textContent = text; el.dataset.tone = tone || ''; el.title = title || '';
  }
  function refreshChip() {
    if (!companyOpen) return;
    if (unsaved) setChip(phone ? 'No copy saved' : 'Unsaved changes', 'warn', savedNote ? savedNote + ' (recovery copy only)' : 'Save or download the file before you close this page.');
    else setChip(savedNote || 'No unsaved changes', 'ok', '');
  }
  window.aeraDirty = () => unsaved;

  async function writeChosenFile(bytes) {
    if (!fileHandle) return false;
    try {
      if (fileHandle.queryPermission && await fileHandle.queryPermission({ mode: 'readwrite' }) !== 'granted') return false;
      const writable = await fileHandle.createWritable();
      await writable.write(bytes); await writable.close();
      return true;
    } catch (e) { return false; }
  }

  async function remember() {
    if (!companyOpen) return;
    try {
      const bytes = bytesOf(await call('snapshot')).slice();
      const savedAt = Date.now();
      const wrote = await writeChosenFile(bytes);
      if (wrote) { unsaved = false; savedNote = 'Saved to file at ' + clock(); }
      else { savedNote = 'Autosaved in browser at ' + clock(); }
      await idbPut('current', {
        name: (state.company || 'Company') + '.aera', company: state.company || '', bytes: bytes.buffer,
        savedAt, unsaved: unsaved && !wrote, handle: fileHandle || null,
      });
    } catch (e) { /* the Python workspace still holds the company; the next change tries again */ }
    refreshChip();
  }

  function autosave() {
    if (!companyOpen) return;
    clearTimeout(autosaveTimer);
    autosaveTimer = setTimeout(remember, 600);
  }
  function markDirty() {
    if (!companyOpen) return;
    unsaved = true; refreshChip(); autosave();
  }

  window.browserFetch = async (url, { method, headers, body }) => {
    if (url.startsWith('/api/companies?')) {
      // There is no folder listing in this edition. Keep the one open file so a sign-in screen's
      // company list stays usable when Load companies is pressed.
      const list = state.path ? [{ path: state.path, metadata: { name: state.company || state.path } }] : [];
      return { ok: true, status: 200, text: async () => JSON.stringify(list) };
    }
    await started;
    const reply = JSON.parse(await call('request', method, url, JSON.stringify(headers), body ?? null));
    const ok = reply.status < 300;
    if (ok && method === 'POST' && !/login|logout|preview|advice|ask|calculate/.test(url)) markDirty();
    return { ok, status: reply.status, text: async () => reply.body };
  };
  window.aeraFlush = () => remember();
  window.addEventListener('beforeunload', e => { if (unsaved) { e.preventDefault(); e.returnValue = ''; } });

  document.addEventListener('DOMContentLoaded', () => {
    const $ = id => document.getElementById(id);
    const header = document.querySelector('header');
    const panel = document.createElement('div');
    panel.id = 'start';
    panel.innerHTML = `<div class="panel" role="dialog" aria-labelledby="start-title">
      <h2 id="start-title">${phone ? 'Aera' : 'Aera in your browser'}</h2>
      <p class="note">${phone ? `Your company is kept on this phone and nothing is uploaded. Removing the app or clearing
      its storage erases it, so save a copy to Downloads often.` : `Your file stays on this device: nothing is uploaded.
      Save it to a file or download it before you close this page. This browser also keeps a recovery copy, but browser
      storage is not a backup.`} Keep your original file. This edition supports USD books with ordinary accounts and
      transactions.</p>
      <p id="resume-row" hidden><button type="button" id="resume-last"></button></p>
      <p id="start-status" role="status">Loading Aera. The first time takes a little while...</p>
      <fieldset id="start-choices" disabled>
        <p><button type="button" class="primary" id="start-example">Open the example company</button></p>
        <label for="start-name">New company name</label>
        <div class="row"><div><input id="start-name" autocomplete="off"></div><button type="button" id="start-new">Create company</button></div>
        <label for="start-file">Or open your own company file (.aera)</label>
        <input id="start-file" type="file" accept=".aera">
        <p id="start-connect-row" hidden><button type="button" id="start-connect">Connect to Aera on a computer instead</button></p>
        <p id="start-back-row" hidden><button type="button" id="start-back">Back to the open company</button></p>
      </fieldset></div>`;
    document.body.appendChild(panel);
    const status = text => { const el = $('start-status'); if (el) el.textContent = text; };

    /* Ask what to do with changes that are not in a file on disk yet. */
    function guardDiscard() {
      if (!unsaved) return Promise.resolve('continue');
      return new Promise(resolve => {
        const box = document.createElement('dialog');
        box.id = 'boot-guard';
        box.innerHTML = `<form method="dialog"><h2>Unsaved changes</h2>
          <p class="note">Changes to <b></b> are not in a file on disk yet.</p>
          <p class="actions"><button value="download" class="primary">Save to file, then continue</button>
          <button value="discard" class="danger">Discard changes and continue</button>
          <button value="cancel">Cancel</button></p></form>`;
        box.querySelector('b').textContent = state.company || 'this company';
        document.body.appendChild(box);
        box.onclose = () => {
          const choice = box.returnValue === 'download' ? 'download' : box.returnValue === 'discard' ? 'discard' : 'cancel';
          box.remove();
          if (choice === 'cancel') { resolve('cancel'); return; }
          if (choice === 'discard') { resolve('continue'); return; }
          saveToFile().then(() => resolve(unsaved ? 'cancel' : 'continue'));
        };
        box.showModal();
      });
    }

    function offerDownload(bytes) {
      if (phone) {
        let text = '';
        for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
        if (phone.save((state.company || 'Company') + '.aera', btoa(text))) {
          unsaved = false; savedNote = 'Copy saved to Downloads at ' + clock(); refreshChip();
        }
        return;
      }
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
      link.download = (state.company || 'Company') + '.aera';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      unsaved = false; savedNote = 'Downloaded at ' + clock(); refreshChip();
    }
    async function download() {
      try {
        const bytes = bytesOf(await call('download'));
        offerDownload(bytes);
        if (companyOpen) await remember();
      } catch (error) { toast(error.message); }
    }
    async function saveToFile() {
      if (!companyOpen) return;
      try {
        const bytes = bytesOf(await call('download'));
        if (!window.showSaveFilePicker) { offerDownload(bytes); await remember(); return; }
        if (!fileHandle) {
          fileHandle = await window.showSaveFilePicker({
            suggestedName: (state.company || 'Company') + '.aera',
            types: [{ description: 'Aera company file', accept: { 'application/octet-stream': ['.aera'] } }],
          });
        }
        const writable = await fileHandle.createWritable();
        await writable.write(bytes); await writable.close();
        unsaved = false; savedNote = 'Saved to file at ' + clock(); refreshChip();
        await idbPut('current', {
          name: (state.company || 'Company') + '.aera', company: state.company || '', bytes: bytes.slice().buffer,
          savedAt: Date.now(), unsaved: false, handle: fileHandle,
        });
      } catch (error) {
        if (error && error.name === 'AbortError') return;
        toast('Could not save: ' + error.message);
      }
    }

    /* Keep the sign-in company list pointed at the file this page has open. Needed when a local
       file gets its first user, or a session ends, because that path never showed the start panel. */
    function ensureSignInCompany() {
      if (!state.path) return;
      const select = $('company');
      if (!select) return;
      if (!Array.from(select.options).some(o => o.value === state.path)) {
        const option = document.createElement('option');
        option.value = state.path; option.textContent = state.company || state.path;
        select.replaceChildren(option);
      }
      select.value = state.path;
    }

    function showSignIn(file) {
      companyOpen = false; state.token = null; state.user = null; state.path = file.path; state.company = file.name;
      const option = document.createElement('option'); option.value = file.path; option.textContent = file.name;
      $('company').replaceChildren(option);
      for (const id of ['shell', 'toolbar', 'signout', 'newwin', 'menu']) { const el = $(id); if (el) el.classList.add('hidden'); }
      $('login').classList.remove('hidden');
      const who = $('who'); if (who) who.textContent = '';
      setChip('', '', '');
      if ($('password')) $('password').value = '';
      msg('This file has user accounts. Sign in with one of them.');
      if ($('username')) $('username').focus();
    }

    async function attempt(working, name, ...args) {
      const hadCompany = companyOpen;
      $('start-choices').disabled = true; status(working);
      try {
        const file = JSON.parse(await call(name, ...args));
        panel.remove(); delete panel.dataset.guarded;
        if (file.sign_in) { showSignIn(file); return; }
        state.path = file.path; state.company = file.name; state.token = file.token; state.user = file.user;
        state.encrypted = !!file.encrypted;
        companyOpen = true; fileHandle = null; savedNote = '';
        unsaved = (name === 'new' || name === 'example');
        refreshChip();
        await openCompany();
        await remember();
      } catch (error) {
        status(error.message); $('start-choices').disabled = false;
        if (hadCompany) toast('Could not open that file. ' + error.message);
      }
    }

    async function fromStart(working, name, ...args) {
      if (panel.dataset.guarded !== 'yes' && await guardDiscard() === 'cancel') return;
      delete panel.dataset.guarded;
      await attempt(working, name, ...args);
    }

    async function openStart() {
      if (!companyOpen) return;
      if (await guardDiscard() === 'cancel') return;
      panel.dataset.guarded = 'yes';
      document.body.appendChild(panel);
      $('start-choices').disabled = false;
      $('start-back-row').hidden = false;
      status('Choose another company. The open company stays in memory until the new one opens.');
      await fillResume();
    }

    async function fillResume() {
      const saved = await idbGet('current');
      const row = $('resume-row'), button = $('resume-last');
      if (!saved || !saved.bytes) { row.hidden = true; return; }
      button.textContent = 'Resume ' + (saved.company || 'last company') + ' (recovery copy from ' + new Date(saved.savedAt).toLocaleString() + ')';
      button.onclick = async () => {
        button.disabled = true;
        try {
          await fromStart('Restoring ' + (saved.company || 'the company') + ' from this browser...', 'upload',
            saved.name || 'Company.aera', new Uint8Array(saved.bytes));
          if (companyOpen && state.company) {
            fileHandle = saved.handle || null;
            unsaved = !!saved.unsaved; savedNote = 'Restored from browser storage at ' + clock(); refreshChip();
            await idbPut('current', { name: saved.name, company: saved.company, bytes: saved.bytes,
              savedAt: saved.savedAt, unsaved: unsaved, handle: fileHandle });
          }
        } finally { button.disabled = false; }
      };
      row.hidden = false;
    }

    $('start-example').onclick = () => fromStart('Building the example company...', 'example');
    $('start-new').onclick = () => fromStart('Creating the company...', 'new', $('start-name').value);
    $('start-file').onchange = async e => {
      const file = e.target.files[0];
      if (file) await fromStart('Opening ' + file.name + '...', 'upload', file.name, new Uint8Array(await file.arrayBuffer()));
      e.target.value = '';
    };
    $('start-back').onclick = () => { panel.remove(); delete panel.dataset.guarded; };

    const chip = document.createElement('span');
    chip.id = 'save-state'; chip.className = 'boot-chip'; chip.setAttribute('role', 'status'); chip.hidden = true;
    header.appendChild(chip);
    const addButton = (id, text, run) => {
      const button = document.createElement('button');
      button.id = id; button.type = 'button'; button.textContent = text;
      button.onclick = run; header.appendChild(button); return button;
    };
    if (phone) {
      const compact = document.createElement('style');
      compact.textContent = 'header{gap:6px;padding:6px 8px}header>button{padding:4px 10px;min-height:40px;font-size:14px}#save-state{font-size:13px;padding:4px 8px}#who{display:none}';
      document.head.appendChild(compact);
    }
    const fileButton = window.showSaveFilePicker && !phone
      ? addButton('save-file', 'Save to file', saveToFile)
      : addButton('save-file', phone ? 'Save a copy' : 'Download file', download);
    fileButton.hidden = true;
    const downloadButton = addButton('download-file', 'Download a copy', download); downloadButton.hidden = true;
    if (phone) downloadButton.style.display = 'none'; // the same as Save a copy
    const openButton = addButton('open-file', phone ? 'Open file' : 'Open another file', openStart); openButton.hidden = true;
    const closeButton = addButton('close-file', 'Close file', async () => {
      if (await guardDiscard() === 'cancel') return;
      unsaved = false;
      await idbDelete('current');
      location.reload();
    }); closeButton.hidden = true;
    const toggleHeader = () => {
      const show = companyOpen;
      chip.hidden = !show;
      for (const button of [fileButton, downloadButton, openButton, closeButton]) button.hidden = !show;
    };
    const syncCompany = () => {
      const visible = !$('shell').classList.contains('hidden');
      if (visible && !companyOpen) { companyOpen = true; fileHandle = null; savedNote = ''; refreshChip(); autosave(); }
      if (!visible) companyOpen = false;
      toggleHeader();
    };
    new MutationObserver(syncCompany).observe($('shell'), { attributes: true, attributeFilter: ['class'] });
    new MutationObserver(() => {
      if (!$('login').classList.contains('hidden')) ensureSignInCompany();
    }).observe($('login'), { attributes: true, attributeFilter: ['class'] });
    toggleHeader();

    if (phone) { $('start-connect-row').hidden = false; $('start-connect').onclick = () => phone.connect(); }
    const recovery = fillResume();
    started.then(async () => {
      status('Ready.'); $('start-choices').disabled = false;
      await recovery;
      // On the phone, go straight back to the company that was open.
      if (phone && !companyOpen && !$('resume-row').hidden) $('resume-last').click();
    }, error => status('Aera could not start: ' + error.message));
  });
})();
