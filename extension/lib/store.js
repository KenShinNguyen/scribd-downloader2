// Finished files, kept in IndexedDB so the service worker and the offscreen
// page (which turns them into blob: URLs) can share them.

const DB_NAME = 'scribd-downloader';
const STORE = 'blobs';
const PAGES = 'pages';
let opening = null;

function open() {
  if (!opening) {
    opening = new Promise((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, 2);
      request.onupgradeneeded = (event) => {
        if (event.oldVersion < 1) request.result.createObjectStore(STORE);
        request.result.createObjectStore(PAGES);
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => {
        opening = null;
        reject(request.error);
      };
    });
  }
  return opening;
}

async function run(mode, action, name = STORE) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(name, mode);
    const request = action(transaction.objectStore(name));
    transaction.oncomplete = () => resolve(request?.result);
    transaction.onerror = () => reject(transaction.error);
    transaction.onabort = () => reject(transaction.error);
  });
}

export const putBlob = (key, blob) => run('readwrite', (store) => store.put(blob, key));
export const getBlob = (key) => run('readonly', (store) => store.get(key));
export const deleteBlob = (key) => run('readwrite', (store) => store.delete(key));
export const clearBlobs = () => run('readwrite', (store) => store.clear());

// A separate store keeps unfinished PDF pages independent of offscreen blobs.
export function pageCache(id, enabled) {
  return {
    async get(n) {
      if (enabled()) return run('readonly', (store) => store.get([id, n]), PAGES);
    },
    async put(n, record) {
      if (enabled()) await run('readwrite', (store) => store.put(record, [id, n]), PAGES);
    },
  };
}

export function prunePages(keep) {
  return run('readwrite', (store) => {
    if (!keep.size) return store.clear();
    const request = store.openKeyCursor();
    request.onsuccess = () => {
      const cursor = request.result;
      if (!cursor) return;
      if (!keep.has(cursor.key[0])) store.delete(cursor.key);
      cursor.continue();
    };
    return request;
  }, PAGES);
}
