import { FormEvent, useEffect, useState } from "react";
import { getAdminOverview, getRefreshHistory, startRefresh, type AdminOverview, type RefreshJob } from "../services/adminApi";
import { dashboardState, isEmptyOverview } from "./adminPresentation";
import "./admin.css";

function formatTimestamp(value: string | null): string {
  if (!value) return "Not available";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Not available" : date.toLocaleString();
}

function statusLabel(value: string): string {
  return value.replaceAll("_", " ");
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
  const [mode, setMode] = useState<"resume" | "smoke" | "full">("resume");
  const [publish, setPublish] = useState(false);

  async function load(activeToken: string) {
    setLoading(true);
    setError("");
    try {
      const [nextOverview, nextHistory] = await Promise.all([
        getAdminOverview(activeToken),
        getRefreshHistory(activeToken),
      ]);
      setOverview(nextOverview);
      setHistory(nextHistory);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not load admin data.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (token) void load(token);
  }, [token]);

  useEffect(() => {
    if (!token || !overview?.current_refresh_job) return;
    const job = overview.current_refresh_job;
    if (job.status === "queued" || job.status === "running") {
      const timer = window.setInterval(() => void load(token), 3000);
      return () => window.clearInterval(timer);
    }
  }, [token, overview?.current_refresh_job?.job_id, overview?.current_refresh_job?.status]);

  function login(event: FormEvent) {
    event.preventDefault();
    const nextToken = tokenInput.trim();
    if (!nextToken) {
      setError("Enter an Admin bearer token.");
      return;
    }
    setError("");
    setToken(nextToken);
    setTokenInput("");
  }

  async function refresh() {
    if (!token) return;
    setLoading(true);
    setError("");
    try {
      await startRefresh(token, mode, publish);
      await load(token);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not start refresh.");
    } finally {
      setLoading(false);
    }
  }

  function logout() {
    setToken("");
    setTokenInput("");
    setOverview(null);
    setHistory([]);
    setError("");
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

  const viewState = dashboardState(loading, error, Boolean(overview));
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

      {error ? <p className="admin-error" role="alert">{error}</p> : null}
      {viewState === "loading" ? (
        <section className="admin-state" aria-live="polite">
          <span className="admin-spinner" aria-hidden="true" />
          <h2>Loading Admin data</h2>
          <p>Requesting aggregate status from the DHARA API.</p>
        </section>
      ) : null}
      {viewState === "error" && !overview ? (
        <section className="admin-state" role="status">
          <h2>Admin data unavailable</h2>
          <p>The dashboard could not connect or the API response was invalid.</p>
          <button type="button" onClick={() => void load(token)}>Try again</button>
        </section>
      ) : null}

      {overview ? (
        <>
          {isEmpty ? (
            <section className="admin-empty" role="status">
              <h2>Awaiting corpus integration</h2>
              <p>No crawl or index records are currently available to this dashboard.</p>
            </section>
          ) : null}

          <section className="metric-grid" aria-label="System health and corpus totals">
            <MetricCard label="API" value={statusLabel(overview.health.api)} />
            <MetricCard label="SQLite crawl store" value={statusLabel(overview.health.sqlite_crawl_store)} />
            <MetricCard label="PostgreSQL" value={statusLabel(overview.health.postgresql)} />
            <MetricCard label="Documents" value={overview.total_documents} />
            <MetricCard label="Chunks" value={overview.total_chunks} />
            <MetricCard label="Embeddings" value={statusLabel(overview.index.embedding_status)} />
          </section>

          <section className="admin-columns">
            <article className="admin-card">
              <h2>Crawl statistics</h2>
              <dl>
                <div><dt>Discovered</dt><dd>{overview.crawl.total_discovered_urls}</dd></div>
                <div><dt>Successful</dt><dd>{overview.crawl.successful_urls}</dd></div>
                <div><dt>Failed</dt><dd>{overview.crawl.failed_urls}</dd></div>
                <div><dt>Skipped</dt><dd>{overview.crawl.skipped_urls}</dd></div>
                <div><dt>Pending</dt><dd>{overview.crawl.pending_urls}</dd></div>
              </dl>
              <p>Last crawl: {formatTimestamp(overview.crawl.last_crawl_timestamp)}</p>
              {overview.crawl.http_failure_summaries.length ? (
                <ul className="failure-list">
                  {overview.crawl.http_failure_summaries.map((item) => <li key={item.reason}>{item.reason}: {item.count}</li>)}
                </ul>
              ) : <p className="empty-copy">No HTTP failures recorded.</p>}
            </article>

            <article className="admin-card">
              <h2>Index statistics</h2>
              <dl>
                <div><dt>Documents scanned</dt><dd>{overview.index.documents_scanned}</dd></div>
                <div><dt>Documents indexed</dt><dd>{overview.index.documents_indexed}</dd></div>
                <div><dt>Reindexed</dt><dd>{overview.index.documents_reindexed}</dd></div>
                <div><dt>Empty documents</dt><dd>{overview.index.empty_documents}</dd></div>
                <div><dt>Total chunks</dt><dd>{overview.index.total_chunks}</dd></div>
              </dl>
              <p>Indexing timestamp: {formatTimestamp(overview.index.indexing_timestamp)}</p>
              {overview.index.embedding_status === "not_configured" || overview.index.embedding_status === "unavailable" ? (
                <p className="empty-copy">Embeddings: Not available yet</p>
              ) : null}
            </article>

            <article className="admin-card refresh-card">
              <h2>Refresh status</h2>
              <div className="admin-controls">
                <label>Mode
                  <select value={mode} onChange={(event) => setMode(event.target.value as typeof mode)}>
                    <option value="resume">Resume</option>
                    <option value="smoke">Smoke</option>
                    <option value="full">Full</option>
                  </select>
                </label>
                <label className="checkbox-label">
                  <input type="checkbox" checked={publish} onChange={(event) => setPublish(event.target.checked)} />
                  Publish to PostgreSQL
                </label>
                <button type="button" onClick={() => void refresh()} disabled={loading || Boolean(overview.current_refresh_job && (overview.current_refresh_job.status === "queued" || overview.current_refresh_job.status === "running"))}>
                  Start refresh
                </button>
              </div>

              {overview.current_refresh_job ? (
                <div className={`job-status job-${overview.current_refresh_job.status}`}>
                  <div className="job-heading">
                    <strong>{overview.current_refresh_job.status.replaceAll("_", " ")}</strong>
                    <span>{overview.current_refresh_job.progress}%</span>
                  </div>
                  <div className="progress-track" aria-label={`Refresh progress ${overview.current_refresh_job.progress}%`}>
                    <div style={{ width: `${overview.current_refresh_job.progress}%` }} />
                  </div>
                  <p><strong>Job:</strong> <code>{overview.current_refresh_job.job_id}</code></p>
                  {overview.current_refresh_job.failure_reason ? <p className="job-failure">Failure: {overview.current_refresh_job.failure_reason}</p> : null}
                  <ol className="stage-list">
                    {overview.current_refresh_job.stages.map((stage) => (
                      <li key={stage.name}>
                        <span>{stage.name}</span>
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
              <h2>Refresh history</h2>
              <span>{history.length} job{history.length === 1 ? "" : "s"}</span>
            </div>
            {history.length ? (
              <div className="history-list">
                {history.map((job) => (
                  <article key={job.job_id}>
                    <code>{job.job_id}</code>
                    <span className={`history-status status-${job.status}`}>{job.status.replaceAll("_", " ")}</span>
                    <span>{job.mode}</span>
                    <time>{formatTimestamp(job.started_at)}</time>
                  </article>
                ))}
              </div>
            ) : <p className="empty-copy">No refresh history is available yet.</p>}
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
