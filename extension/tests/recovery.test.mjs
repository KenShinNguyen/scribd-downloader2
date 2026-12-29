import assert from 'node:assert/strict';
import { test } from 'node:test';
import { PDFDocument } from '../vendor/pdf-lib.esm.min.js';
import { pdfBuilder } from '../lib/pdf.js';
import { pendingFormats } from '../lib/outputs.js';
import { restoreJobs, snapshot, trimHistory } from '../lib/queue.js';

const job = {
  id: 'a', site: 'scribd', status: 'running', formats: ['pdf', 'txt'],
  openUrl: 'https://www.scribd.com/embeds/123/content',
  files: [{ format: 'txt', downloadId: 7 }], sourceTabId: 4,
};

test('cold recovery pauses unfinished work without stale tabs or duplicate files', () => {
  const saved = snapshot([job, { ...job, id: 'b', status: 'queued' }]);
  const restored = restoreJobs(undefined, saved);
  assert.deepEqual(restored.map((j) => j.status), ['paused', 'paused']);
  assert.equal(restored[0].sourceTabId, undefined);
  assert.deepEqual(pendingFormats(restored[0]), ['pdf']);
  assert.deepEqual(restoreJobs([], saved), []);
});

test('worker restart leaves queued jobs eligible and pauses interrupted work', () => {
  const jobs = restoreJobs([job, { ...job, status: 'queued' }]);
  assert.deepEqual(jobs.map((j) => j.status), ['paused', 'queued']);
});

test('all saved formats are terminal after a worker interruption', () => {
  const items = [{ ...job, formats: ['txt'] }, { ...job, formats: ['txt'], warning: 'restricted pages' }];
  assert.deepEqual(restoreJobs(undefined, snapshot(items)).map((j) => j.status), ['done', 'partial']);
});

test('disk history excludes private sessions, passwords and raw URLs or errors', () => {
  const saved = snapshot([
    { ...job, openUrl: job.openUrl + '?secret_password=private' },
    { ...job, privateSession: true },
    { ...job, error: 'private', displayUrl: 'private', step: 'private' },
  ]);
  assert.equal(saved.length, 1);
  assert.ok(!JSON.stringify(saved).includes('private'));
});

test('history keeps fifty most recent finished jobs plus every active job', () => {
  const finished = Array.from({ length: 55 }, (_, id) => ({ id, status: 'done' }));
  const result = trimHistory([{ ...job, status: 'paused' }, ...finished, job]);
  assert.equal(result.length, 52);
  assert.equal(result[0].status, 'paused');
  assert.equal(result[1].id, 5);
  assert.equal(result.at(-1), job);
});

async function sheet(width) {
  const pdf = await PDFDocument.create();
  pdf.addPage([width, 200]);
  return pdf.save();
}

function memoryCache() {
  const records = new Map();
  return {
    get: async (i) => records.get(i),
    put: async (i, record) => records.set(i, record),
  };
}

test('resumed PDF reuses verified sheets, reprints changes and preserves order', async () => {
  const cache = memoryCache();
  const first = await pdfBuilder(() => {}, cache);
  await first.append(() => sheet(101), 1, 'a');
  await first.append(() => sheet(102), 2, 'b');
  const resumed = await pdfBuilder(() => {}, cache);
  await resumed.append(() => assert.fail('unexpected reprint'), 1, 'a');
  await resumed.append(() => sheet(202), 2, 'changed');
  await resumed.append(() => sheet(103), 3, 'c');
  const pdf = await PDFDocument.load(await resumed.finish(3));
  assert.deepEqual(pdf.getPages().map((page) => page.getWidth()), [101, 202, 103]);
});

test('unreadable checkpoints and full storage fall back to fresh printing', async () => {
  const builder = await pdfBuilder(() => {}, {
    get: async () => ({ fingerprint: 'a', bytes: new Uint8Array(0) }),
    put: async () => { throw new Error('Quota exceeded'); },
  });
  await builder.append(() => sheet(100), 1, 'a');
  await assert.rejects(builder.finish(2), /count mismatch/);
  assert.equal((await PDFDocument.load(await builder.finish(1))).getPageCount(), 1);
});

test('cancellation during checkpoint lookup prevents further printing', async () => {
  const controller = new AbortController();
  const builder = await pdfBuilder(() => controller.signal.throwIfAborted(), {
    get: async () => { controller.abort(); },
  });
  await assert.rejects(builder.append(() => assert.fail('printed'), 1, 'a'), { name: 'AbortError' });
});

test('a modified but still parseable checkpoint is printed again', async () => {
  const cache = memoryCache();
  const first = await pdfBuilder(() => {}, cache);
  await first.append(() => sheet(101), 1, 'a');
  const record = await cache.get(1);
  record.bytes = await sheet(999);
  const resumed = await pdfBuilder(() => {}, cache);
  await resumed.append(() => sheet(102), 1, 'a');
  const pdf = await PDFDocument.load(await resumed.finish(1));
  assert.equal(pdf.getPage(0).getWidth(), 102);
});
