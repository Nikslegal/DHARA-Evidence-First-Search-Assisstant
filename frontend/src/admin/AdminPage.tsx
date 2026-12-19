import { FormEvent, useEffect, useState } from "react";
import { AdminApiError, getAdminOverview, getRefreshHistory, getRefreshJob, startRefresh, type AdminOverview, type RefreshJob } from "../services/adminApi";
import {
  availabilityLabel,
  crawlFailureSummaryLabel,
  dashboardState,
  dataAvailability,
  displayMetric,
  embeddingCoverageLabel,
  isEmptyOverview,
  observedEmbeddingValuesLabel,
  postgresqlMetricsAvailability,
  postgresqlMetricsStatusLabel,
  recordedTimestampLabel,
} from "./adminPresentation";
import {
  formatRefreshDuration,
  formatRefreshTimestamp,
  isRefreshJobActive,
  monitorRefreshJob,
  refreshControlsDisabled,
  refreshErrorMessage,
  refreshJobDurationMs,
  submitRefresh,
  summarizeRefreshHistory,
} from "./refreshWorkflow";
import "./admin.css";

function formatTimestamp(value: string | null): string {
  if (!value) return "Not available";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Not available" : date.toLocaleString();
}

function temporaryError(caught: unknown): boolean {
  return caught instanceof AdminApiError
    ? caught.kind === "temporarily_unavailable"
    : caught instanceof TypeError;
}

function MetricCard({ label, value, detail }: { label: string; value: string | number; detail?: string }) {
  return (
    <article className="metric-card">
      <span>{label}</span>
      <strong>{value}</strong>
      {detail ? <small>{detail}</small> : null}
    </article>
  );
}

export function AdminPage() {
  const [token, setToken] = useState("");
  const [tokenInput, setTokenInput] = useState("");
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [history, setHistory] = useState<RefreshJob[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [temporarilyUnavailable, setTemporarilyUnavailable] = useState(false);
  const [refreshStarting, setRefreshStarting] = useState(false);
  const [refreshError, setRefreshError] = useState("");
  const [refreshJob, setRefreshJob] = useState<RefreshJob | null>(null);
  const [mode, setMode] = useState<"resume" | "smoke" | "full">("resume");
  const [publish, setPublish] = useState(false);
  const [timingNow, setTimingNow] = useState(Date.now());
  const monitoredJob = refreshJob ?? overview?.current_refresh_job ?? null;
  const historyForTiming = monitoredJob
    ? [monitoredJob, ...history.filter((job) => job.job_id !== monitoredJob.job_id)]
    : history;
  const refreshTiming = summarizeRefreshHistory(historyForTiming);

  async function load(activeToken: string) {
    setLoading(true);
    setError("");
    setTemporarilyUnavailable(false);
    try {
      const [nextOverview, nextHistory] = await Promise.all([
        getAdminOverview(activeToken),
        getRefreshHistory(activeToken),
      ]);
      setOverview(nextOverview);
      setHistory(nextHistory);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not load admin data.");
      setTemporarilyUnavailable(temporaryError(caught));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (token) void load(token);
  }, [token]);

  useEffect(() => {
    if (!token || !monitoredJob || !isRefreshJobActive(monitoredJob)) return;
    const jobId = monitoredJob.job_id;
    return monitorRefreshJob(
      jobId,
      (jobId, signal) => getRefreshJob(token, jobId, signal),
      {
        onJob: (job) => {
          setRefreshJob(job);
          setRefreshError("");
        },
        onError: (caught) => setRefreshError(refreshErrorMessage(caught)),
        onComplete: async () => {
          setRefreshError("");
          await load(token);
        },
      },
    );
  }, [token, monitoredJob?.job_id]);

  useEffect(() => {
    if (monitoredJob?.status !== "running") return;
    setTimingNow(Date.now());
    const timer = window.setInterval(() => setTimingNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [monitoredJob?.job_id, monitoredJob?.status]);

  function login(event: FormEvent) {
    event.preventDefault();
    const nextToken = tokenInput.trim();
    if (!nextToken) {
      setError("Enter an Admin bearer token.");
      return;
    }
    setError("");
    setLoading(true);
    setToken(nextToken);
    setTokenInput("");
  }

  async function refresh() {
    if (!token || refreshControlsDisabled(monitoredJob, refreshStarting)) return;
    setRefreshStarting(true);
    setRefreshError("");
    try {
      const job = await submitRefresh(
        mode,
        (message) => window.confirm(message),
        () => startRefresh(token, mode, publish),
      );
      if (!job) return;
      setRefreshJob(job);
      if (!isRefreshJobActive(job)) {
        await load(token);
      }
    } catch (caught) {
      setRefreshError(refreshErrorMessage(caught));
    } finally {
      setRefreshStarting(false);
    }
  }

  function logout() {
    setToken("");
    setTokenInput("");
    setOverview(null);
    setHistory([]);
    setError("");
    setRefreshError("");
    setRefreshJob(null);
  }

  if (!token) {
    return (
      <main className="admin-login">
        <form onSubmit={login}>
          <p className="admin-eyebrow">DHARA administration</p>
          <h1>Secure admin access</h1>
          <p className="admin-login-copy">Enter the server-configured bearer token. It remains in memory only and is cleared on logout or reload.</p>
          <label htmlFor="admin-token">Admin bearer token</label>
          <input id="admin-token" type="password" value={tokenInput} onChange={(event) => setTokenInput(event.target.value)} autoComplete="off" />
          {error ? <p className="admin-error" role="alert">{error}</p> : null}
          <button type="submit">Unlock dashboard</button>
        </form>
      </main>
    );
  }

  const viewState = dashboardState(
    loading,
    error,
    Boolean(overview),
    temporarilyUnavailable,
  );
  const sqliteState = dataAvailability(overview?.health.sqlite_crawl_store);
  const postgresState = dataAvailability(overview?.health.postgresql);
  const postgresMetricsState = postgresqlMetricsAvailability(
    overview?.postgresql_publishing.connection_status,
    overview?.postgresql_publishing.metrics_status,
  );
  const embeddingState = dataAvailability(overview?.index.embedding_metrics_status);
  const isEmpty = isEmptyOverview(overview);

  return (
    <main className="admin-shell">
      <header className="admin-header">
        <div>
          <p className="admin-eyebrow">DHARA operations</p>
          <h1>Admin dashboard</h1>
        </div>
        <div className="admin-header-actions">
          <button type="button" onClick={() => void load(token)} disabled={loading}>Refresh data</button>
          <button type="button" className="secondary" onClick={logout}>Lock dashboard</button>
        </div>
      </header>

      {loading && overview ? (
        <p className="admin-loading-note" role="status">Refreshing dashboard data…</p>
      ) : null}
      {error ? <p className="admin-error" role="alert">{error}</p> : null}
      {refreshError ? <p className="admin-error" role="alert">{refreshError}</p> : null}
      {viewState === "loading" ? (
        <section className="admin-state" aria-live="polite">
          <span className="admin-spinner" aria-hidden="true" />
          <h2>Loading Admin data</h2>
          <p>Requesting aggregate status from the DHARA API.</p>
        </section>
      ) : null}
      {viewState === "error" && !overview ? (
        <section className="admin-state" role="status">
          <h2>Dashboard error</h2>
          <p>{error || "The API response could not be used. Retry or check the server logs."}</p>
          <button type="button" onClick={() => void load(token)}>Try again</button>
        </section>
      ) : null}
      {viewState === "temporarily_unavailable" && !overview ? (
        <section className="admin-state" role="status">
          <h2>Temporarily unavailable</h2>
          <p>{error || "Admin monitoring could not be reached. Check the backend connection and retry."}</p>
          <button type="button" onClick={() => void load(token)}>Try again</button>
        </section>
      ) : null}

      {overview ? (
        <>
          {isEmpty ? (
            <section className="admin-empty" role="status">
              <h2>No crawl or index records</h2>
              <p>The connected SQLite crawl store currently contains no records.</p>
            </section>
          ) : null}

          <section className="metric-grid" aria-label="System health and corpus totals">
            <MetricCard
              label="API"
              value={overview.health.api === "connected" ? "Available" : "Temporarily unavailable"}
            />
            <MetricCard
              label="SQLite crawl store"
              value={availabilityLabel(sqliteState)}
            />
            <MetricCard
              label="PostgreSQL"
              value={availabilityLabel(postgresMetricsState)}
              detail={postgresState === "not_configured" ? "Awaiting PostgreSQL integration" : undefined}
            />
            <MetricCard
              label="Stored documents (SQLite)"
              value={displayMetric(overview.total_documents, sqliteState)}
            />
            <MetricCard
              label="Stored chunks (SQLite)"
              value={displayMetric(overview.total_chunks, sqliteState)}
            />
            <MetricCard
              label="Embedding coverage (SQLite)"
              value={embeddingCoverageLabel(
                overview.index.embedding_coverage_percent,
                overview.index.eligible_chunks,
                embeddingState,
              )}
            />
          </section>

          <section className="admin-columns">
            <article className="admin-card">
              <h2>Crawl statistics</h2>
              {sqliteState === "available" ? (
                <>
                  <dl>
                    <div><dt>Discovered</dt><dd>{displayMetric(overview.crawl.total_discovered_urls, sqliteState)}</dd></div>
                    <div><dt>Successful</dt><dd>{displayMetric(overview.crawl.successful_urls, sqliteState)}</dd></div>
                    <div><dt>Failed</dt><dd>{displayMetric(overview.crawl.failed_urls, sqliteState)}</dd></div>
                    <div><dt>Skipped</dt><dd>{displayMetric(overview.crawl.skipped_urls, sqliteState)}</dd></div>
                    <div><dt>Pending</dt><dd>{displayMetric(overview.crawl.pending_urls, sqliteState)}</dd></div>
                  </dl>
                  <p>Latest crawl checkpoint: {formatTimestamp(overview.crawl.last_crawl_timestamp)}</p>
                </>
              ) : (
                <p className="availability-notice" role="status">
                  Crawl statistics: {availabilityLabel(sqliteState)}.
                </p>
              )}
              {sqliteState === "available" && overview.crawl.http_failure_summaries.length ? (
                <>
                  <h3>{crawlFailureSummaryLabel(overview.crawl.http_failure_summaries.length)}</h3>
                  <ul className="failure-list">
                    {overview.crawl.http_failure_summaries.map((item) => <li key={item.reason}>{item.reason}: {item.count}</li>)}
                  </ul>
                </>
              ) : sqliteState === "available" ? (
                <p className="empty-copy">{crawlFailureSummaryLabel(0)}</p>
              ) : null}
            </article>

            <article className="admin-card">
              <h2>SQLite index statistics</h2>
              {sqliteState === "available" ? (
                <>
                  <dl>
                    <div><dt>Stored crawl documents</dt><dd>{displayMetric(overview.total_documents, sqliteState)}</dd></div>
                    <div><dt>Stored chunks</dt><dd>{displayMetric(overview.index.total_chunks, sqliteState)}</dd></div>
                    <div><dt>Empty documents</dt><dd>{displayMetric(overview.index.empty_documents, sqliteState)}</dd></div>
                  </dl>
                  <p>
                    Last successful indexing in recorded admin refreshes: {recordedTimestampLabel(
                      overview.last_successful_refresh_indexing,
                      formatTimestamp,
                    )}
                  </p>
                  <p>
                    Global last-indexed time: {recordedTimestampLabel(
                      overview.last_successful_indexing,
                      formatTimestamp,
                    )}
                  </p>
                  <h3>Embedding health (SQLite)</h3>
                  <dl>
                    <div>
                      <dt>Database availability</dt>
                      <dd>{availabilityLabel(embeddingState)}</dd>
                    </div>
                    <div>
                      <dt>Configured embedding model</dt>
                      <dd>{overview.index.configured_embedding_model}</dd>
                    </div>
                    <div>
                      <dt>Configured dimension</dt>
                      <dd>{overview.index.configured_embedding_dimension}</dd>
                    </div>
                    <div>
                      <dt>Model version</dt>
                      <dd>{overview.index.embedding_model_version ?? "Not recorded"}</dd>
                    </div>
                    <div>
                      <dt>Eligible chunks</dt>
                      <dd>{displayMetric(overview.index.eligible_chunks, embeddingState)}</dd>
                    </div>
                    <div>
                      <dt>Valid embedded chunks</dt>
                      <dd>{displayMetric(overview.index.valid_embedded_chunks, embeddingState)}</dd>
                    </div>
                    <div>
                      <dt>Missing or invalid embeddings</dt>
                      <dd>{displayMetric(overview.index.missing_or_invalid_embeddings, embeddingState)}</dd>
                    </div>
                    <div>
                      <dt>Coverage</dt>
                      <dd>{embeddingCoverageLabel(
                        overview.index.embedding_coverage_percent,
                        overview.index.eligible_chunks,
                        embeddingState,
                      )}</dd>
                    </div>
                    <div>
                      <dt>Observed stored model IDs</dt>
                      <dd>{observedEmbeddingValuesLabel(
                        overview.index.observed_embedding_model_ids,
                        embeddingState,
                      )}</dd>
                    </div>
                    <div>
                      <dt>Observed stored dimensions</dt>
                      <dd>{observedEmbeddingValuesLabel(
                        overview.index.observed_embedding_dimensions,
                        embeddingState,
                      )}</dd>
                    </div>
                  </dl>
                </>
              ) : (
                <p className="availability-notice" role="status">
                  Index statistics: {availabilityLabel(sqliteState)}.
                </p>
              )}
            </article>

            <article className="admin-card postgresql-card">
              <h2>PostgreSQL publishing and monitoring</h2>
              <p className="availability-notice" role="status">
                Connection: {availabilityLabel(postgresState)}. Metrics: {postgresqlMetricsStatusLabel(
                  overview.postgresql_publishing.metrics_status,
                )}.
              </p>
              <dl>
                <div><dt>Published documents</dt><dd>{displayMetric(
                  overview.postgresql_publishing.published_documents,
                  postgresMetricsState,
                )}</dd></div>
                <div><dt>Published chunks</dt><dd>{displayMetric(
                  overview.postgresql_publishing.published_chunks,
                  postgresMetricsState,
                )}</dd></div>
                <div><dt>Valid embeddings</dt><dd>{displayMetric(
                  overview.postgresql_publishing.valid_embeddings,
                  postgresMetricsState,
                )}</dd></div>
                <div><dt>Missing or incompatible embeddings</dt><dd>{displayMetric(
                  overview.postgresql_publishing.missing_or_incompatible_embeddings,
                  postgresMetricsState,
                )}</dd></div>
                <div><dt>Embedding coverage</dt><dd>{embeddingCoverageLabel(
                  overview.postgresql_publishing.embedding_coverage_percent,
                  overview.postgresql_publishing.published_chunks,
                  postgresMetricsState,
                )}</dd></div>
                <div><dt>Configured embedding model</dt><dd>{overview.postgresql_publishing.configured_embedding_model_id}</dd></div>
                <div><dt>Configured dimension</dt><dd>{overview.postgresql_publishing.configured_embedding_dimension}</dd></div>
                <div><dt>Observed model IDs</dt><dd>{observedEmbeddingValuesLabel(
                  overview.postgresql_publishing.observed_embedding_model_ids,
                  postgresMetricsState,
                )}</dd></div>
                <div><dt>Observed dimensions</dt><dd>{observedEmbeddingValuesLabel(
                  overview.postgresql_publishing.observed_embedding_dimensions,
                  postgresMetricsState,
                )}</dd></div>
              </dl>
              <h3>Publishing history</h3>
              <p className="empty-copy">Unavailable: durable publish history is not recorded.</p>
              <h3>Source-to-published consistency</h3>
              <p className="empty-copy">Indeterminate: complete source-to-PostgreSQL reconciliation is not available.</p>
            </article>

            <article className="admin-card refresh-card">
              <h2>Refresh status</h2>
              <div className="admin-controls">
                <label>Mode
                  <select
                    value={mode}
                    onChange={(event) => setMode(event.target.value as typeof mode)}
                    disabled={refreshControlsDisabled(monitoredJob, refreshStarting)}
                  >
                    <option value="resume">Resume</option>
                    <option value="smoke">Smoke</option>
                    <option value="full">Full</option>
                  </select>
                </label>
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={publish}
                    onChange={(event) => setPublish(event.target.checked)}
                    disabled={refreshControlsDisabled(monitoredJob, refreshStarting)}
                  />
                  Publish to PostgreSQL
                </label>
                <button
                  type="button"
                  onClick={() => void refresh()}
                  disabled={loading || refreshControlsDisabled(monitoredJob, refreshStarting)}
                >
                  {refreshStarting ? "Starting refresh…" : "Start refresh"}
                </button>
              </div>

              {monitoredJob ? (
                <div className={`job-status job-${monitoredJob.status}`}>
                  <div className="job-heading">
                    <strong>{monitoredJob.status.replaceAll("_", " ")}</strong>
                    {typeof monitoredJob.progress === "number"
                      ? <span>{monitoredJob.progress}%</span>
                      : <span>Progress unavailable</span>}
                  </div>
                  {typeof monitoredJob.progress === "number" ? (
                    <div
                      className="progress-track"
                      role="progressbar"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={monitoredJob.progress}
                      aria-label={`Refresh progress ${monitoredJob.progress}%`}
                    >
                      <div style={{ width: `${monitoredJob.progress}%` }} />
                    </div>
                  ) : (
                    <div className="progress-track progress-indeterminate" role="progressbar" aria-label="Refresh progress unavailable">
                      <div />
                    </div>
                  )}
                  <p><strong>Job:</strong> <code>{monitoredJob.job_id}</code></p>
                  <p><strong>Mode:</strong> {monitoredJob.mode}</p>
                  {monitoredJob.failure_reason ? <p className="job-failure">Failure: {monitoredJob.failure_reason}</p> : null}
                  <ol className="stage-list">
                    {monitoredJob.stages.map((stage) => (
                      <li key={stage.name}>
                        <div>
                          <span>{stage.name}</span>
                          {Object.entries(stage.counts).length ? (
                            <small className="stage-counts">
                              {Object.entries(stage.counts)
                                .map(([name, count]) => `${name}: ${count}`)
                                .join(" · ")}
                            </small>
                          ) : null}
                          {stage.failure_reason ? <small className="job-failure">{stage.failure_reason}</small> : null}
                        </div>
                        <strong>{stage.status.replaceAll("_", " ")}</strong>
                      </li>
                    ))}
                  </ol>
                </div>
              ) : <p className="empty-copy">No active refresh job.</p>}
            </article>
          </section>

          <section className="admin-card history-card">
            <div className="section-heading">
              <h2>Refresh History &amp; Timing</h2>
              <span>{historyForTiming.length} job{historyForTiming.length === 1 ? "" : "s"}</span>
            </div>
            <dl className="refresh-timing-grid">
              <div>
                <dt>First recorded refresh</dt>
                <dd>{formatRefreshTimestamp(refreshTiming.firstRefresh?.started_at ?? null)}</dd>
              </div>
              <div>
                <dt>Last refresh started</dt>
                <dd>{formatRefreshTimestamp(refreshTiming.latestRefresh?.started_at ?? null)}</dd>
              </div>
              <div>
                <dt>Last refresh completed</dt>
                <dd>{formatRefreshTimestamp(refreshTiming.latestRefresh?.completed_at ?? null)}</dd>
              </div>
              <div>
                <dt>Last successful refresh</dt>
                <dd>{formatRefreshTimestamp(refreshTiming.lastSuccessfulRefresh?.completed_at ?? null)}</dd>
              </div>
              <div>
                <dt>Previous completion to current start</dt>
                <dd>{formatRefreshDuration(refreshTiming.previousCompletionToCurrentStartMs)}</dd>
              </div>
              {refreshTiming.latestRefresh?.status === "running" ? (
                <div>
                  <dt>Current refresh duration</dt>
                  <dd>{formatRefreshDuration(refreshJobDurationMs(refreshTiming.latestRefresh, timingNow))}</dd>
                </div>
              ) : refreshTiming.latestRefresh?.status === "queued" ? (
                <div>
                  <dt>Current refresh duration</dt>
                  <dd>Queued</dd>
                </div>
              ) : null}
            </dl>
            {historyForTiming.length ? (
              <div className="history-list">
                {historyForTiming.map((job) => {
                  const duration = refreshJobDurationMs(job, timingNow);
                  return (
                    <article key={job.job_id}>
                      <code>{job.job_id}</code>
                      <span className={`history-status status-${job.status}`}>{job.status.replaceAll("_", " ")}</span>
                      <span>{job.mode}</span>
                      <time>Started {formatRefreshTimestamp(job.started_at)}</time>
                      <time>Completed {formatRefreshTimestamp(job.completed_at)}</time>
                      <span>
                        {job.status === "running"
                          ? `Running for ${formatRefreshDuration(duration)}`
                          : `Duration ${formatRefreshDuration(duration)}`}
                      </span>
                    </article>
                  );
                })}
              </div>
            ) : <p className="empty-copy">Not recorded yet.</p>}
          </section>

          <section className="evaluation-card admin-card">
            <div className="section-heading">
              <h2>Evaluation</h2>
              <span>Corpus benchmark pending</span>
            </div>
            <p className="evaluation-notice">Metrics are not connected to a live PostgreSQL corpus and have not been invented.</p>
            <div className="evaluation-grid">
              {[
                "Answer correctness",
                "Citation accuracy",
                "Retrieval relevance",
                "Unsupported claims",
                "Abstention accuracy",
                "Response latency",
                "Language-wise performance",
              ].map((metric) => (
                <article key={metric}>
                  <span>{metric}</span>
                  <strong>Not available yet</strong>
                </article>
              ))}
            </div>
          </section>
        </>
      ) : null}
    </main>
  );
}
