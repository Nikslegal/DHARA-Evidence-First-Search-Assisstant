import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("./refreshWorkflow.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
const workflow = await import(moduleUrl);

function job(status, jobId = "fixture-job") {
  return {
    job_id: jobId,
    status,
    mode: "resume",
    publish_requested: false,
    started_at: "2026-01-01T00:00:00Z",
    completed_at: null,
    progress: 5,
    stages: [],
    failure_reason: null,
  };
}

function fakeScheduler() {
  const timers = [];
  return {
    timers,
    schedule(callback, delayMs) {
      const timer = { callback, delayMs, cancelled: false };
      timers.push(timer);
      return timer;
    },
    cancel(timer) {
      timer.cancelled = true;
    },
  };
}

const flush = () => new Promise((resolve) => setImmediate(resolve));

test("smoke and resume refresh submit without full-refresh confirmation", async () => {
  const submitted = [];
  const confirm = () => {
    throw new Error("only full refreshes require confirmation");
  };
  const start = async (mode) => {
    submitted.push(mode);
    return job("queued", `${mode}-job`);
  };

  const smoke = await workflow.submitRefresh("smoke", confirm, () => start("smoke"));
  const resume = await workflow.submitRefresh("resume", confirm, () => start("resume"));

  assert.deepEqual(submitted, ["smoke", "resume"]);
  assert.equal(smoke.job_id, "smoke-job");
  assert.equal(resume.job_id, "resume-job");
});

test("full refresh requires confirmation before submission", async () => {
  let submissions = 0;
  let confirmation = "";
  const start = async () => {
    submissions += 1;
    return job("queued", "full-job");
  };

  const declined = await workflow.submitRefresh(
    "full",
    (message) => {
      confirmation = message;
      return false;
    },
    start,
  );
  assert.equal(declined, null);
  assert.match(confirmation, /full refresh/i);
  assert.equal(submissions, 0);

  const accepted = await workflow.submitRefresh("full", () => true, start);
  assert.equal(accepted.job_id, "full-job");
  assert.equal(submissions, 1);
});

test("submitted refresh retains the backend job ID", async () => {
  const response = job("queued", "backend-returned-id");
  const result = await workflow.submitRefresh("smoke", () => false, async () => response);

  assert.equal(result, response);
  assert.equal(result.job_id, "backend-returned-id");
});

test("job monitor polls the specific job until completion then stops", async () => {
  const scheduler = fakeScheduler();
  const fetchedIds = [];
  const observed = [];
  const completed = [];
  const responses = [job("running"), job("completed")];

  workflow.monitorRefreshJob(
    "fixture-job",
    async (jobId) => {
      fetchedIds.push(jobId);
      return responses.shift();
    },
    {
      onJob: (next) => observed.push(next.status),
      onError: (error) => assert.fail(String(error)),
      onComplete: (next) => completed.push(next.status),
    },
    {
      intervalMs: 17,
      schedule: scheduler.schedule,
      cancelSchedule: scheduler.cancel,
    },
  );
  await flush();

  assert.deepEqual(fetchedIds, ["fixture-job"]);
  assert.equal(scheduler.timers[0].delayMs, 17);
  scheduler.timers[0].callback();
  await flush();

  assert.deepEqual(fetchedIds, ["fixture-job", "fixture-job"]);
  assert.deepEqual(observed, ["running", "completed"]);
  assert.deepEqual(completed, ["completed"]);
  assert.equal(scheduler.timers.length, 1);
});

test("failed jobs are reported as terminal and are not polled again", async () => {
  const scheduler = fakeScheduler();
  const completed = [];
  const observed = [];
  const responses = [
    job("running"),
    { ...job("failed", "failed-job"), failure_reason: "Refresh stage failed." },
  ];
  const stop = workflow.monitorRefreshJob(
    "failed-job",
    async () => responses.shift(),
    {
      onJob: (next) => observed.push(next),
      onError: (error) => assert.fail(String(error)),
      onComplete: (next) => completed.push(next),
    },
    { schedule: scheduler.schedule, cancelSchedule: scheduler.cancel },
  );

  await flush();
  scheduler.timers[0].callback();
  await flush();
  stop();

  assert.equal(observed[1].status, "failed");
  assert.equal(observed[1].failure_reason, "Refresh stage failed.");
  assert.equal(completed[0].job_id, "failed-job");
  assert.equal(scheduler.timers.length, 1);
});

test("active refresh disables conflicting actions; terminal jobs do not", () => {
  assert.equal(workflow.refreshControlsDisabled(job("queued"), false), true);
  assert.equal(workflow.refreshControlsDisabled(job("running"), false), true);
  assert.equal(workflow.refreshControlsDisabled(job("completed"), false), false);
  assert.equal(workflow.refreshControlsDisabled(null, true), true);
});

test("refresh errors distinguish authentication, duplicate, timeout and unavailable", () => {
  assert.match(
    workflow.refreshErrorMessage({ kind: "authentication" }),
    /authentication failed/i,
  );
  assert.match(
    workflow.refreshErrorMessage({ kind: "conflict" }),
    /already active/i,
  );
  assert.match(
    workflow.refreshErrorMessage({ kind: "timeout" }),
    /timed out/i,
  );
  assert.match(
    workflow.refreshErrorMessage({ kind: "temporarily_unavailable" }),
    /temporarily unavailable/i,
  );
});

test("temporary polling errors retry but authentication errors stop polling", async () => {
  const temporaryScheduler = fakeScheduler();
  const temporaryErrors = [];
  workflow.monitorRefreshJob(
    "temporary-job",
    async () => {
      throw { kind: "temporarily_unavailable" };
    },
    {
      onJob: () => assert.fail("no job should be returned"),
      onError: (error) => temporaryErrors.push(error),
      onComplete: () => assert.fail("job should not complete"),
    },
    {
      schedule: temporaryScheduler.schedule,
      cancelSchedule: temporaryScheduler.cancel,
    },
  );
  await flush();
  assert.equal(temporaryErrors.length, 1);
  assert.equal(temporaryScheduler.timers.length, 1);

  const authScheduler = fakeScheduler();
  const authErrors = [];
  workflow.monitorRefreshJob(
    "auth-job",
    async () => {
      throw { kind: "authentication" };
    },
    {
      onJob: () => assert.fail("no job should be returned"),
      onError: (error) => authErrors.push(error),
      onComplete: () => assert.fail("job should not complete"),
    },
    { schedule: authScheduler.schedule, cancelSchedule: authScheduler.cancel },
  );
  await flush();
  assert.equal(authErrors.length, 1);
  assert.equal(authScheduler.timers.length, 0);
});

test("monitor cleanup cancels scheduled polls and aborts in-flight requests", async () => {
  const scheduled = fakeScheduler();
  const stopScheduled = workflow.monitorRefreshJob(
    "scheduled-job",
    async () => job("running"),
    {
      onJob: () => {},
      onError: (error) => assert.fail(String(error)),
      onComplete: () => assert.fail("job should remain active"),
    },
    { schedule: scheduled.schedule, cancelSchedule: scheduled.cancel },
  );
  await flush();
  const timer = scheduled.timers[0];
  stopScheduled();
  assert.equal(timer.cancelled, true);

  let requestSignal;
  let finishRequest;
  const stopInFlight = workflow.monitorRefreshJob(
    "in-flight-job",
    (_jobId, signal) => {
      requestSignal = signal;
      return new Promise((resolve) => {
        finishRequest = resolve;
      });
    },
    {
      onJob: () => assert.fail("cancelled request must not publish state"),
      onError: (error) => assert.fail(String(error)),
      onComplete: () => assert.fail("cancelled request must not complete"),
    },
  );
  await flush();
  stopInFlight();
  finishRequest(job("running"));
  await flush();

  assert.equal(requestSignal.aborted, true);
});

function timedJob(jobId, status, startedAt, completedAt = null) {
  return {
    ...job(status, jobId),
    started_at: startedAt,
    completed_at: completedAt,
  };
}

test("first refresh and missing history show recorded and not-recorded states", () => {
  const first = timedJob(
    "first",
    "completed",
    "2026-01-01T10:00:00Z",
    "2026-01-01T10:05:00Z",
  );
  const firstSummary = workflow.summarizeRefreshHistory([first]);
  const emptySummary = workflow.summarizeRefreshHistory([]);

  assert.equal(firstSummary.firstRefresh.job_id, "first");
  assert.equal(firstSummary.latestRefresh.job_id, "first");
  assert.equal(firstSummary.lastSuccessfulRefresh.job_id, "first");
  assert.equal(firstSummary.previousCompletionToCurrentStartMs, null);
  assert.equal(emptySummary.firstRefresh, null);
  assert.equal(emptySummary.latestRefresh, null);
  assert.equal(emptySummary.lastSuccessfulRefresh, null);
  assert.equal(workflow.formatRefreshTimestamp(null), "Not recorded");
  assert.equal(workflow.formatRefreshDuration(null), "Not recorded");
});

test("subsequent refresh interval uses previous completion and current start", () => {
  const previous = timedJob(
    "previous",
    "completed",
    "2026-01-01T10:00:00Z",
    "2026-01-01T10:10:00Z",
  );
  const current = timedJob("current", "running", "2026-01-01T10:40:00Z");
  const summary = workflow.summarizeRefreshHistory([current, previous]);

  assert.equal(summary.previousCompletionToCurrentStartMs, 30 * 60 * 1000);
  assert.equal(summary.latestRefresh.job_id, "current");
});

test("running duration is live and completed duration uses backend timestamps", () => {
  const running = timedJob("running", "running", "2026-01-01T10:00:00Z");
  const completed = timedJob(
    "completed",
    "completed",
    "2026-01-01T10:00:00Z",
    "2026-01-01T10:02:03Z",
  );

  assert.equal(
    workflow.refreshJobDurationMs(running, Date.parse("2026-01-01T10:00:45Z")),
    45_000,
  );
  assert.equal(
    workflow.refreshJobDurationMs(completed, Date.now()),
    123_000,
  );
  assert.equal(workflow.formatRefreshDuration(3_723_000), "1h 2m 3s");
});

test("failed refresh duration is shown but failed jobs never count as successful", () => {
  const previousSuccess = timedJob(
    "success",
    "completed_with_warnings",
    "2026-01-01T10:00:00Z",
    "2026-01-01T10:01:00Z",
  );
  const failed = timedJob(
    "failed",
    "failed",
    "2026-01-01T10:05:00Z",
    "2026-01-01T10:06:30Z",
  );
  const summary = workflow.summarizeRefreshHistory([previousSuccess, failed]);

  assert.equal(summary.latestRefresh.job_id, "failed");
  assert.equal(summary.lastSuccessfulRefresh.job_id, "success");
  assert.equal(workflow.refreshJobDurationMs(failed), 90_000);
});

test("refresh timestamps are formatted in the browser's local time", () => {
  const timestamp = "2026-01-02T03:04:05Z";
  assert.equal(
    workflow.formatRefreshTimestamp(timestamp),
    new Date(timestamp).toLocaleString(),
  );
  assert.equal(
    workflow.formatRefreshTimestamp("not-a-timestamp"),
    "Not available",
  );
});
