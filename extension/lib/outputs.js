// Persist each confirmed download before starting the next format so a
// retry (including after a service worker restart) skips completed files.
export function pendingFormats(job) {
  return job.formats.filter((format) => !job.files.some((file) => file.format === format));
}

export async function saveOutputs(job, saveOne, persist, signal) {
  const errors = [];
  for (const format of pendingFormats(job)) {
    signal.throwIfAborted();
    let downloadId;
    try {
      downloadId = await saveOne(format);
    } catch (error) {
      signal.throwIfAborted();
      errors.push(`${format.toUpperCase()}: ${error.message || error}`);
      continue;
    }
    job.files.push({ format, downloadId });
    await persist();
  }
  signal.throwIfAborted();
  if (errors.length) throw new Error(errors.join('. '));
}
