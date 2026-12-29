import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PDFDocument } from '../vendor/pdf-lib.esm.min.js';
import { exportScribd, exportStudocu } from '../lib/engine.js';
import { waitForDownload } from '../lib/download.js';
import { planDownloads } from '../lib/url.js';
import { pendingFormats, saveOutputs } from '../lib/outputs.js';

test('a generated suffix cannot collide with a previous title', () => {
  const { jobs } = planDownloads(['1/A', '2/a-3', '3/A'].map((path) => 'scribd.com/document/' + path));
  assert.deepEqual(jobs.map((job) => job.baseName), ['A', 'a-3', 'A-3-1']);
});

function chromeDownload(t, state) {
  const cancel = t.mock.fn(async () => {});
  globalThis.chrome = { downloads: { search: async () => state ? [{ state }] : [], cancel } };
  t.after(() => { delete globalThis.chrome; });
  return cancel;
}

test('a download that already finished is confirmed immediately', async (t) => {
  chromeDownload(t, 'complete');
  await waitForDownload(1, new AbortController().signal);
});

test('interruption and unknown id are errors', async (t) => {
  chromeDownload(t, 'interrupted');
  await assert.rejects(waitForDownload(1, new AbortController().signal), /interrupted/);
  chromeDownload(t, null);
  await assert.rejects(waitForDownload(2, new AbortController().signal), /could not confirm/);
});

test('timeout cancels an unconfirmed download and never reports success', async (t) => {
  const cancel = chromeDownload(t, 'in_progress');
  let now = 0;
  t.mock.method(Date, 'now', () => now += 120_001);
  await assert.rejects(waitForDownload(42, new AbortController().signal), /Timed out/);
  assert.deepEqual(cancel.mock.calls[0].arguments, [42]);
});

test('user cancellation stops Chrome and prevents saving the next format', async (t) => {
  const cancel = chromeDownload(t, 'in_progress');
  const controller = new AbortController();
  const job = { formats: ['pdf', 'txt'], files: [] };
  const save = t.mock.fn(async () => {
    controller.abort();
    await waitForDownload(7, controller.signal);
  });
  await assert.rejects(saveOutputs(job, save, () => {}, controller.signal), { name: 'AbortError' });
  assert.equal(save.mock.callCount(), 1);
  assert.equal(cancel.mock.callCount(), 1);
});

test('retry saves only previously failed formats', async () => {
  const signal = new AbortController().signal;
  const job = { formats: ['pdf', 'docx', 'txt'], files: [] };
  const save = async (format) => {
    if (format === 'docx') throw new Error('disk error');
    return format === 'pdf' ? 1 : 2;
  };
  const snapshots = [];
  const persist = () => snapshots.push(job.files.length);
  await assert.rejects(saveOutputs(job, save, persist, signal), /DOCX: disk error/);
  assert.deepEqual(pendingFormats(job), ['docx']);
  await saveOutputs(job, async () => 3, persist, signal);
  assert.deepEqual(job.files.map((file) => file.format), ['pdf', 'txt', 'docx']);
  assert.deepEqual(snapshots, [1, 2, 3]);
});

function context(overrides = {}) {
  const scripts = {
    startBatch: () => ({ supported: true, failed: [] }),
    checkBatch: (ready) => ({ ready, fonts: true }),
    isolatePage: () => ({ width: 100, height: 200 }),
    studocuClonePage: () => ({ width: 100, height: 200 }),
    studocuCloneReady: () => true,
    studocuIsolate: () => true,
    ...overrides,
  };
  return {
    job: { formats: ['pdf'] },
    waitForCount: async () => ({ count: 3, hasManager: true }),
    evaluate: async (fn, ...args) => scripts[fn.name]?.(...args),
    send: async () => {},
    onProgress() {},
    checkCancel() {},
    printPage: async () => {
      const pdf = await PDFDocument.create();
      pdf.addPage();
      return pdf.save();
    },
  };
}

test('a missing page cannot produce a successful short Scribd PDF', async () => {
  let tries = 0;
  const ctx = context({ isolatePage: (n) => {
    if (n === 2) { tries++; return null; }
    return { width: 100, height: 200 };
  } });
  await assert.rejects(exportScribd(ctx), /Page 2 of 3/);
  assert.equal(tries, 4);
});

test('temporary page failure recovers and produces exactly three sheets', async () => {
  let first = true;
  const ctx = context({ isolatePage: () => {
    if (first) { first = false; return null; }
    return { width: 100, height: 200 };
  } });
  const { pdf } = await exportScribd(ctx);
  assert.equal((await PDFDocument.load(pdf)).getPageCount(), 3);
});

test('empty DOM placeholders cannot pass as extracted content', async () => {
  const ctx = context({ extractPages: () => [{ pageNum: 1, width: 0, height: 0 }] });
  ctx.job.formats = ['txt'];
  await assert.rejects(exportScribd(ctx), /read page 1/);
});

test('Studocu missing DOM element is not a premium restriction', async () => {
  const ctx = context({ studocuLoadPage: () => ({ exists: false, loaded: false }) });
  await assert.rejects(exportStudocu(ctx), /Page 1 was not found/);
});

test('only an explicit restriction permits a partial Studocu PDF', async () => {
  const ctx = context({ studocuLoadPage: (i) => ({ exists: true, locked: i === 1, loaded: i !== 1 }) });
  const result = await exportStudocu(ctx);
  assert.equal(result.pageCount, 2);
  assert.equal(result.lockedPages, 1);
  assert.equal(result.totalPages, 3);
  assert.equal((await PDFDocument.load(result.pdf)).getPageCount(), 2);
});
