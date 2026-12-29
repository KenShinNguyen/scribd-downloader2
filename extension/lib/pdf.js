import { PDFDocument } from '../vendor/pdf-lib.esm.min.js';

// Copy each sheet as it arrives. Keep only the destination and one source
// in memory. Optional checkpoints belong to one job and one rendered page.
export async function pdfBuilder(checkCancel, cache) {
  const merged = await PDFDocument.create();

  async function checksum(bytes) {
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(digest)).join('.');
  }

  async function read(bytes) {
    const source = await PDFDocument.load(bytes);
    if (source.getPageCount() !== 1) throw new Error('Expected one PDF sheet per page.');
    return source;
  }

  return {
    async append(print, number, fingerprint) {
      checkCancel();
      const useCache = cache && fingerprint;
      let source;
      if (useCache) {
        const record = await cache.get(number).catch(() => null);
        if (record?.fingerprint === fingerprint) {
          const actual = await checksum(record.bytes).catch(() => null);
          if (actual && actual === record.checksum) source = await read(record.bytes).catch(() => null);
        }
      }
      if (!source) {
        checkCancel();
        const bytes = await print();
        source = await read(bytes);
        // Quota errors must not prevent an otherwise valid export.
        if (useCache) {
          const digest = await checksum(bytes).catch(() => null);
          if (digest) await cache.put(number, { fingerprint, bytes, checksum: digest }).catch(() => {});
        }
      }
      checkCancel();
      const [page] = await merged.copyPages(source, [0]);
      merged.addPage(page);
    },
    async finish(expected) {
      checkCancel();
      if (merged.getPageCount() !== expected) throw new Error('PDF page count mismatch.');
      return merged.save();
    },
  };
}
