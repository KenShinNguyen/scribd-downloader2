// Service worker: owns the download queue.
//
// The popup and the in-page button only send messages ("enqueue", "cancel",
// ...). Job state lives in chrome.storage.session, so any open popup updates
// itself by listening for storage changes.

import { waitForDownload } from './lib/download.js';
import { pendingFormats, saveOutputs } from './lib/outputs.js';
import { buildDocx } from './lib/docx.js';
import { CancelledError, exportDocument } from './lib/engine.js';
import { createImageLoader } from './lib/images.js';
import { renderText } from './lib/layout.js';
import { ACTIVE, canRemember, restoreJobs, snapshot, trimHistory } from './lib/queue.js';
import { clearBlobs, putBlob, pageCache, prunePages } from './lib/store.js';
import { normalizeFormats, planDownloads, redactUrl } from './lib/url.js';

const MIME = {
  pdf: 'application/pdf',
  txt: 'text/plain;charset=utf-8',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
};
let remember = false;
let writes = Promise.resolve();

/** @type {Array<object>} */
let jobs = [];
let running = false;
let loaded = null;
let activeController = null;

// ---------------------------------------------------------------- state

function load() {
  if (!loaded) {
    loaded = (async () => {
      await chrome.storage.local.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' });
      const [session, local] = await Promise.all([
        chrome.storage.session.get('jobs'),
        chrome.storage.local.get(['remember', 'history']),
      ]);
      remember = !!local.remember;
      jobs = restoreJobs(session.jobs, remember ? local.history : []);
      await cleanupPages();
      await clearBlobs().catch(() => {});
      await save();
    })();
  }
  return loaded;
}

async function cleanupPages() {
  const keep = remember ? jobs.filter((job) =>
    canRemember(job) && ['running', 'paused', 'queued', 'error'].includes(job.status)
    && pendingFormats(job).includes('pdf')
  ).map((job) => job.id) : [];
  await prunePages(new Set(keep)).catch(() => {});
}

// Serialize transitions. Frequent progress updates stay in session storage.
function save(durable = true) {
  writes = writes.catch(() => {}).then(async () => {
    jobs = trimHistory(jobs);
    await chrome.storage.session.set({ jobs });
    if (durable) {
      await chrome.storage.local.set({ remember, history: remember ? snapshot(jobs) : [] });
    }
    updateBadge();
  });
  return writes;
}

function updateBadge() {
  const active = jobs.filter((job) => ACTIVE.has(job.status));
  const current = jobs.find((job) => job.status === 'running');
  let text = '';
  if (current && current.total) text = `${Math.floor((100 * current.page) / current.total)}%`;
  else if (active.length) text = String(active.length);
  chrome.action.setBadgeText({ text });
  chrome.action.setBadgeBackgroundColor({ color: '#C96442' });
  chrome.action.setBadgeTextColor?.({ color: '#FFFFFF' });
}

function notifyTab(job) {
  if (job.sourceTabId === undefined || job.sourceTabId === null) return;
  const { id, status, page, total, error, step, warning } = job;
  chrome.tabs.sendMessage(job.sourceTabId, { type: 'job-update', job: { id, status, page, total, error, step, warning } }).catch(() => {});
}

let lastSave = 0;
async function update(job, changes, { force = false } = {}) {
  Object.assign(job, changes);
  // Page-by-page progress is frequent; write at most ~5 times a second.
  if (force || Date.now() - lastSave > 200) {
    lastSave = Date.now();
    await save(force);
    notifyTab(job);
  }
}

// ---------------------------------------------------------------- saving

async function ensureOffscreen() {
  if (await chrome.offscreen.hasDocument()) return;
  await chrome.offscreen.createDocument({
    url: 'offscreen.html',
    reasons: ['BLOBS'],
    justification: 'Create a blob URL so the finished document can be saved to Downloads.',
  });
}

/** Save bytes to the Downloads folder. Returns Chrome's download id. */
async function saveFile(bytes, filename, mime, signal) {
  signal.throwIfAborted();
  const key = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  await putBlob(key, new Blob([bytes], { type: mime }));
  await ensureOffscreen();
  try {
    const created = await chrome.runtime.sendMessage({ target: 'offscreen', type: 'create-url', key });
    if (!created?.url) throw new Error(created?.error || 'Could not prepare the file.');
    signal.throwIfAborted();
    const downloadId = await chrome.downloads.download({
      url: created.url,
      filename,
      conflictAction: 'uniquify',
      saveAs: false,
    });
    await waitForDownload(downloadId, signal);
    return downloadId;
  } finally {
    await chrome.runtime.sendMessage({ target: 'offscreen', type: 'release-url', key }).catch(() => {});
  }
}

// ---------------------------------------------------------------- queue

async function runJob(job, signal) {
  if (!pendingFormats(job).length) {
    await update(job, { status: job.warning ? 'partial' : 'done', step: '' }, { force: true });
    return;
  }
  await update(job, { status: 'running', step: 'Opening document', page: 0, total: 0, error: '' }, { force: true });

  const cache = remember && canRemember(job) && job.site === 'scribd'
    ? pageCache(job.id, () => remember) : null;
  const result = await exportDocument({ ...job, cache, formats: pendingFormats(job) }, {
    signal,
    isCancelled: () => signal.aborted,
    onProgress: (progress) => {
      update(job, progress);
    },
  });

  const notes = job.warning ? [job.warning] : [];
  if (result.lockedPages) {
    const note = `${result.lockedPages} of ${result.totalPages} pages were restricted on Studocu and omitted`;
    if (!notes.includes(note)) notes.push(note);
  }
  async function saveOne(format) {
    let bytes;
    if (format === 'pdf') {
      bytes = result.pdf;
    } else if (format === 'txt') {
      bytes = new TextEncoder().encode(renderText(result.pages));
    } else {
      await update(job, { step: 'Building Word file' }, { force: true });
      const loadImage = createImageLoader(signal);
      await loadImage.preload(result.pages.flatMap((page) => page.images.map((image) => image.src)));
      const docx = await buildDocx(result.pages, { loadImage, signal });
      if (docx.failedImages) notes.push(`${docx.failedImages} image(s) could not be added to Word`);
      bytes = docx.bytes;
    }
    if (!bytes) throw new Error('Missing file data.');
    await update(job, { step: `Saving ${format.toUpperCase()}` }, { force: true });
    return saveFile(bytes, `${job.name}.${format}`, MIME[format], signal);
  }
  await saveOutputs(job, saveOne, async () => {
    job.warning = notes.join('. ');
    job.page = result.pageCount;
    job.total = result.totalPages;
    await save();
  }, signal);
  await update(
    job,
    { status: notes.length ? 'partial' : 'done', step: '', page: result.pageCount,
      total: result.totalPages, warning: notes.join('. ') },
    { force: true }
  );
}

async function pump() {
  if (running) return;
  running = true;
  try {
    for (;;) {
      const job = jobs.find((candidate) => candidate.status === 'queued');
      if (!job) break;
      activeController = new AbortController();
      try {
        await runJob(job, activeController.signal);
      } catch (error) {
        const paused = activeController.signal.reason === 'pause';
        const wasCancelled = error instanceof CancelledError || activeController.signal.aborted;
        await update(
          job,
          wasCancelled
            ? { status: paused ? 'paused' : 'cancelled', step: '', error: '' }
            : { status: 'error', step: '', error: String(error?.message || error) },
          { force: true }
        );
      }
      activeController = null;
      await cleanupPages();
    }
  } finally {
    running = false;
    if (await chrome.offscreen.hasDocument().catch(() => false)) {
      await chrome.offscreen.closeDocument().catch(() => {});
    }
  }
}

async function enqueue(urls, formats, sourceTabId, privateSession) {
  const active = jobs.filter((job) => ACTIVE.has(job.status));
  const plan = planDownloads(urls, {
    ids: new Set(active.map((job) => job.docId)),
    names: new Set(active.map((job) => job.name)),
  });
  const chosen = normalizeFormats(formats);

  for (const item of plan.jobs) {
    jobs.push({
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      createdAt: Date.now(),
      privateSession,
      docId: item.info.key,
      site: item.info.site,
      name: item.baseName,
      title: item.info.slug ? item.info.slug.replace(/[-_]+/g, ' ').trim() : `Document ${item.info.docId}`,
      displayUrl: redactUrl(item.url.trim()),
      openUrl: item.info.openUrl,
      formats: chosen,
      status: 'queued',
      step: '',
      page: 0,
      total: 0,
      error: '',
      warning: '',
      files: [],
      sourceTabId: sourceTabId ?? null,
    });
  }
  await save();
  pump();
  return { added: plan.jobs.length, invalid: plan.invalid.map(redactUrl), duplicates: plan.duplicates.length };
}

async function handle(message, sender) {
  await load();
  switch (message.type) {
    case 'ready':
      return { ok: true };
    case 'enqueue': {
      let formats = message.formats;
      if (!formats) formats = (await chrome.storage.local.get('formats')).formats;
      const privateSession = Boolean(sender.tab?.incognito || message.incognito || chrome.extension?.inIncognitoContext);
      return enqueue(message.urls || [], formats, message.fromPage ? sender.tab?.id : null, privateSession);
    }
    case 'remember':
      remember = !!message.enabled;
      await save();
      await cleanupPages();
      return { ok: true };
    case 'resume': {
      const job = jobs.find((item) => item.id === message.id);
      if (job?.status === 'paused') {
        job.status = 'queued';
        await save();
        pump();
      }
      return { ok: true };
    }
    case 'pause':
    case 'cancel': {
      const job = jobs.find((candidate) => candidate.id === message.id);
      const pause = message.type === 'pause';
      if (job?.status === 'running') {
        activeController?.abort(pause ? 'pause' : new CancelledError());
      } else if (job && ACTIVE.has(job.status)) {
        job.status = pause ? 'paused' : 'cancelled';
        notifyTab(job);
        await save();
        if (!pause) await cleanupPages();
      }
      return { ok: true };
    }
    case 'retry': {
      const job = jobs.find((candidate) => candidate.id === message.id);
      if (job && !ACTIVE.has(job.status)) {
        if (!pendingFormats(job).length) {
          job.files = [];
          job.warning = '';
        }
        Object.assign(job, { status: 'queued', error: '', page: 0, total: 0 });
        await save();
        pump();
      }
      return { ok: true };
    }
    case 'remove':
      jobs = jobs.filter((job) => job.id !== message.id || ACTIVE.has(job.status));
      await save();
      await cleanupPages();
      return { ok: true };
    case 'clear-finished':
      jobs = jobs.filter((job) => ACTIVE.has(job.status));
      await save();
      await cleanupPages();
      return { ok: true };
    default:
      return undefined;
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.target === 'offscreen') return false;
  handle(message, sender)
    .then((response) => sendResponse(response))
    .catch((error) => sendResponse({ error: String(error?.message || error) }));
  return true;
});

chrome.runtime.onStartup.addListener(() => load());
chrome.runtime.onInstalled.addListener(() => load().then(pump));
load().then(pump);
