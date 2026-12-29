// A download id only confirms that Chrome accepted the request. Polling
// also catches small files that completed before we received the id.
export async function waitForDownload(downloadId, signal) {
  const downloads = chrome.downloads;
  const deadline = Date.now() + 120_000;
  for (;;) {
    const [item] = await downloads.search({ id: downloadId });
    if (!item) throw new Error('Chrome could not confirm the download.');
    if (item.state === 'complete') return;
    if (item.state === 'interrupted') {
      throw new Error(`Chrome could not save the file (${item.error || 'interrupted'}).`);
    }
    if (signal.aborted || Date.now() >= deadline) {
      // Do not release the blob while Chrome is still reading from it.
      await downloads.cancel(downloadId).catch(() => {});
      const [last] = await downloads.search({ id: downloadId });
      if (last?.state === 'complete') return;
      signal.throwIfAborted();
      throw new Error('Timed out waiting for Chrome to save the file. Check Downloads and retry.');
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}
