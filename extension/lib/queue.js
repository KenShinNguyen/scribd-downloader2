import { pendingFormats } from './outputs.js';

export const ACTIVE = new Set(['queued', 'running', 'paused']);

export function trimHistory(jobs) {
  const active = jobs.filter((job) => ACTIVE.has(job.status)).length;
  let excess = jobs.length - active - 50;
  return jobs.filter((job) => ACTIVE.has(job.status) || excess-- <= 0);
}

// No raw user input, tab ids, error strings or URL query parameters on disk.
export function canRemember(job) {
  return !job.privateSession && !new URL(job.openUrl).search;
}

export function snapshot(jobs) {
  return jobs.filter(canRemember).map((job) => {
    const { id, docId, site, name, title, openUrl, formats, files, status, page, total, warning, createdAt } = job;
    return { id, docId, site, name, title, openUrl, formats, files, status, page, total, warning, createdAt };
  });
}

export function restoreJobs(session, saved) {
  const cold = session == null;
  return (session ?? saved ?? []).map((item) => {
    const job = { displayUrl: item.openUrl, error: '', step: '', ...item };
    if (job.status === 'running' || (cold && job.status === 'queued')) {
      if (pendingFormats(job).length) {
        job.status = 'paused';
      } else {
        job.status = job.warning ? 'partial' : 'done';
      }
      job.step = '';
    }
    return job;
  });
}
