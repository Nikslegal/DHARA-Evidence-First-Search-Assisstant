import type { RefreshJob } from "../services/adminApi";

export type RefreshMode = "smoke" | "full" | "resume";

export function isRefreshJobActive(job: RefreshJob | null | undefined): boolean {
  return job?.status === "queued" || job?.status === "running";
}

export function refreshControlsDisabled(
  job: RefreshJob | null | undefined,
  starting: boolean,
): boolean {
  return starting || isRefreshJobActive(job);
}

export async function submitRefresh(
  mode: RefreshMode,
  confirmFullRefresh: (message: string) => boolean,
  start: () => Promise<RefreshJob>,
): Promise<RefreshJob | null> {
  if (
    mode === "full"
    && !confirmFullRefresh(
      "A full refresh may take longer and process the complete configured inventory. Start it?",
    )
  ) {
    return null;
  }
  return start();
}

export function refreshErrorMessage(error: unknown): string {
  if (
    typeof error !== "object"
    || error === null
    || !("kind" in error)
    || typeof error.kind !== "string"
  ) {
    return "Could not monitor the refresh job. Retry or check the job status.";
  }

  switch (error.kind) {
    case "authentication":
      return "Admin authentication failed. Lock the dashboard and sign in again.";
    case "conflict":
      return "A refresh is already active. Monitor that job before starting another.";
    case "timeout":
      return "The Admin API request timed out. Check the job status before retrying.";
    case "temporarily_unavailable":
      return "The refresh service is temporarily unavailable. Monitoring will retry.";
    default:
      return "The refresh request failed. Check the job status and refresh history.";
  }
}

export type RefreshHistoryTiming = {
  firstRefresh: RefreshJob | null;
  latestRefresh: RefreshJob | null;
  lastSuccessfulRefresh: RefreshJob | null;
  previousCompletionToCurrentStartMs: number | null;
};

function timestampValue(value: string | null): number | null {
  if (!value) return null;
  const timestamp = Date.parse(value);
  return Number.isFinite(timestamp) ? timestamp : null;
}

export function summarizeRefreshHistory(jobs: readonly RefreshJob[]): RefreshHistoryTiming {
  const ordered = [...jobs].sort(
    (left, right) => Date.parse(left.started_at) - Date.parse(right.started_at),
  );
  const firstRefresh = ordered[0] ?? null;
  const latestRefresh = ordered.at(-1) ?? null;
  const lastSuccessfulRefresh = [...ordered].reverse().find(
    (job) => job.status === "completed" || job.status === "completed_with_warnings",
  ) ?? null;
  if (!latestRefresh) {
    return {
      firstRefresh: null,
      latestRefresh: null,
      lastSuccessfulRefresh,
      previousCompletionToCurrentStartMs: null,
    };
  }

  const currentStart = timestampValue(latestRefresh.started_at);
  const previousCompletion = ordered
    .filter((job) => job.job_id !== latestRefresh.job_id)
    .map((job) => ({ job, completedAt: timestampValue(job.completed_at) }))
    .filter(
      (item): item is { job: RefreshJob; completedAt: number } =>
        item.completedAt !== null
        && currentStart !== null
        && item.completedAt <= currentStart,
    )
    .sort((left, right) => right.completedAt - left.completedAt)[0];

  return {
    firstRefresh,
    latestRefresh,
    lastSuccessfulRefresh,
    previousCompletionToCurrentStartMs: previousCompletion && currentStart !== null
      ? currentStart - previousCompletion.completedAt
      : null,
  };
}

export function refreshJobDurationMs(
  job: RefreshJob,
  now: number = Date.now(),
): number | null {
  const startedAt = timestampValue(job.started_at);
  if (startedAt === null) return null;

  const completedAt = timestampValue(job.completed_at);
  if (completedAt !== null) return Math.max(0, completedAt - startedAt);
  if (job.status === "queued" || job.status === "running") {
    return Math.max(0, now - startedAt);
  }
  return null;
}

export function formatRefreshDuration(durationMs: number | null): string {
  if (durationMs === null || !Number.isFinite(durationMs)) return "Not recorded";
  let seconds = Math.floor(Math.max(0, durationMs) / 1000);
  const days = Math.floor(seconds / 86_400);
  seconds %= 86_400;
  const hours = Math.floor(seconds / 3_600);
  seconds %= 3_600;
  const minutes = Math.floor(seconds / 60);
  seconds %= 60;
  const parts: string[] = [];
  if (days) parts.push(`${days}d`);
  if (hours || days) parts.push(`${hours}h`);
  if (minutes || hours || days) parts.push(`${minutes}m`);
  parts.push(`${seconds}s`);
  return parts.join(" ");
}

export function formatRefreshTimestamp(value: string | null): string {
  if (!value) return "Not recorded";
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime())
    ? "Not available"
    : timestamp.toLocaleString();
}

type RefreshJobFetcher = (
  jobId: string,
  signal: AbortSignal,
) => Promise<RefreshJob>;

type RefreshMonitorCallbacks = {
  onJob: (job: RefreshJob) => void;
  onError: (error: unknown) => void;
  onComplete: (job: RefreshJob) => void | Promise<void>;
};

type RefreshMonitorOptions = {
  intervalMs?: number;
  schedule?: (callback: () => void, delayMs: number) => ReturnType<typeof setTimeout>;
  cancelSchedule?: (timer: ReturnType<typeof setTimeout>) => void;
};

export function monitorRefreshJob(
  jobId: string,
  fetchJob: RefreshJobFetcher,
  callbacks: RefreshMonitorCallbacks,
  options: RefreshMonitorOptions = {},
): () => void {
  const intervalMs = options.intervalMs ?? 3000;
  const schedule = options.schedule ?? globalThis.setTimeout;
  const cancelSchedule = options.cancelSchedule ?? globalThis.clearTimeout;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let requestController: AbortController | undefined;

  const stop = () => {
    stopped = true;
    if (timer !== undefined) {
      cancelSchedule(timer);
      timer = undefined;
    }
    requestController?.abort();
  };

  const scheduleNext = () => {
    if (!stopped) {
      timer = schedule(() => {
        timer = undefined;
        void poll();
      }, intervalMs);
    }
  };

  const poll = async () => {
    if (stopped) return;
    requestController = new AbortController();
    try {
      const job = await fetchJob(jobId, requestController.signal);
      if (stopped) return;
      callbacks.onJob(job);
      if (!isRefreshJobActive(job)) {
        stop();
        void Promise.resolve(callbacks.onComplete(job)).catch(callbacks.onError);
        return;
      }
      scheduleNext();
    } catch (error) {
      if (stopped || requestController.signal.aborted) return;
      callbacks.onError(error);
      const retryable = (
        typeof error === "object"
        && error !== null
        && "kind" in error
        && (error.kind === "timeout" || error.kind === "temporarily_unavailable")
      );
      if (retryable) scheduleNext();
      else stop();
    }
  };

  void poll();
  return stop;
}
