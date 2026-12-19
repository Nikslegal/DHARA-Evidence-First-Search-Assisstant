export type RefreshJob = {
  job_id: string;
  status: "queued" | "running" | "completed" | "completed_with_warnings" | "failed";
  mode: "smoke" | "full" | "resume";
  publish_requested: boolean;
  started_at: string;
  completed_at: string | null;
  progress: number;
  stages: Array<{
    name: "crawl" | "index" | "publish" | "validate";
    status: "pending" | "running" | "completed" | "completed_with_warnings" | "failed" | "skipped";
    started_at: string | null;
    completed_at: string | null;
    counts: Record<string, number>;
    failure_reason: string | null;
  }>;
  failure_reason: string | null;
};

export type AdminOverview = {
  health: {
    api: "connected" | "unavailable";
    sqlite_crawl_store: "connected" | "not_connected" | "not_configured" | "unavailable";
    postgresql: "connected" | "not_connected" | "not_configured";
  };
  crawl: {
    total_discovered_urls: number | null;
    successful_urls: number | null;
    failed_urls: number | null;
    skipped_urls: number | null;
    pending_urls: number | null;
    http_failure_summaries: Array<{ reason: string; count: number }>;
    last_crawl_timestamp: string | null;
    last_successful_crawl_timestamp: string | null;
  };
  index: {
    documents_scanned: number | null;
    documents_indexed: number | null;
    documents_reindexed: number | null;
    empty_documents: number | null;
    total_chunks: number | null;
    embedding_status: "connected" | "not_connected" | "unavailable" | "not_configured";
    embedding_metrics_status: "available" | "not_connected" | "unavailable" | "not_configured";
    configured_embedding_model: string;
    configured_embedding_dimension: number;
    embedding_model_version: string | null;
    eligible_chunks: number | null;
    valid_embedded_chunks: number | null;
    missing_or_invalid_embeddings: number | null;
    embedding_coverage_percent: number | null;
    observed_embedding_model_ids: string[] | null;
    observed_embedding_dimensions: number[] | null;
    indexing_timestamp: string | null;
  };
  postgresql_publishing: {
    connection_status: "connected" | "disconnected" | "not_configured";
    metrics_status: "available" | "unavailable" | "schema_error" | "query_error";
    published_documents: number | null;
    published_chunks: number | null;
    valid_embeddings: number | null;
    missing_or_incompatible_embeddings: number | null;
    embedding_coverage_percent: number | null;
    configured_embedding_model_id: string;
    configured_embedding_dimension: number;
    observed_embedding_model_ids: string[] | null;
    observed_embedding_dimensions: number[] | null;
  };
  total_documents: number | null;
  total_chunks: number | null;
  current_refresh_job: RefreshJob | null;
  last_successful_crawl: string | null;
  last_successful_indexing: string | null;
  last_successful_refresh_indexing: string | null;
  last_successful_publishing: string | null;
  recent_failures: Array<{ reason: string; count: number }>;
};

export type AdminApiErrorKind =
  | "authentication"
  | "conflict"
  | "timeout"
  | "temporarily_unavailable"
  | "request";

export class AdminApiError extends Error {
  constructor(
    message: string,
    readonly kind: AdminApiErrorKind,
    readonly status?: number,
  ) {
    super(message);
    this.name = "AdminApiError";
  }
}

function apiBase(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  return typeof configured === "string" && configured.trim()
    ? configured.trim().replace(/\/$/, "")
    : "http://127.0.0.1:8000";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function requireRecord(value: unknown, name: string): Record<string, unknown> {
  if (!isRecord(value)) throw new Error(`Admin API returned an invalid ${name}.`);
  return value;
}

function requireArray(value: unknown, name: string): unknown[] {
  if (!Array.isArray(value)) throw new Error(`Admin API returned an invalid ${name}.`);
  return value;
}

export function validateAdminOverview(value: unknown): AdminOverview {
  const overview = requireRecord(value, "overview");
  requireRecord(overview.health, "health");
  requireRecord(overview.crawl, "crawl statistics");
  const index = requireRecord(overview.index, "index statistics");
  const postgresql = requireRecord(overview.postgresql_publishing, "PostgreSQL monitoring");
  requireArray(overview.recent_failures, "failure summary");
  const isNullableCount = (candidate: unknown): boolean =>
    candidate === null
    || (typeof candidate === "number" && Number.isInteger(candidate) && candidate >= 0);
  if (!isNullableCount(overview.total_documents) || !isNullableCount(overview.total_chunks)) {
    throw new Error("Admin API returned incomplete overview statistics.");
  }
  if (
    typeof index.configured_embedding_model !== "string"
    || typeof index.configured_embedding_dimension !== "number"
    || !Number.isInteger(index.configured_embedding_dimension)
    || index.configured_embedding_dimension < 1
    || ![
      "available",
      "not_connected",
      "not_configured",
      "unavailable",
    ].includes(String(index.embedding_metrics_status))
    || (index.embedding_model_version !== null && typeof index.embedding_model_version !== "string")
    || !isNullableCount(index.eligible_chunks)
    || !isNullableCount(index.valid_embedded_chunks)
    || !isNullableCount(index.missing_or_invalid_embeddings)
    || (
      index.embedding_coverage_percent !== null
      && (
        typeof index.embedding_coverage_percent !== "number"
        || !Number.isFinite(index.embedding_coverage_percent)
        || index.embedding_coverage_percent < 0
        || index.embedding_coverage_percent > 100
      )
    )
    || (
      index.observed_embedding_model_ids !== null
      && (!Array.isArray(index.observed_embedding_model_ids)
        || index.observed_embedding_model_ids.some((item) => typeof item !== "string"))
    )
    || (
      index.observed_embedding_dimensions !== null
      && (!Array.isArray(index.observed_embedding_dimensions)
        || index.observed_embedding_dimensions.some(
          (item) => typeof item !== "number" || !Number.isInteger(item) || item < 1,
        ))
    )
  ) {
    throw new Error("Admin API returned invalid embedding metrics.");
  }
  const isStringArrayOrNull = (candidate: unknown): boolean => candidate === null
    || (Array.isArray(candidate) && candidate.every((item) => typeof item === "string"));
  const isDimensionArrayOrNull = (candidate: unknown): boolean => candidate === null
    || (Array.isArray(candidate)
      && candidate.every((item) => typeof item === "number" && Number.isInteger(item) && item > 0));
  if (
    !["connected", "disconnected", "not_configured"].includes(String(postgresql.connection_status))
    || !["available", "unavailable", "schema_error", "query_error"].includes(String(postgresql.metrics_status))
    || typeof postgresql.configured_embedding_model_id !== "string"
    || typeof postgresql.configured_embedding_dimension !== "number"
    || !Number.isInteger(postgresql.configured_embedding_dimension)
    || postgresql.configured_embedding_dimension < 1
    || !isNullableCount(postgresql.published_documents)
    || !isNullableCount(postgresql.published_chunks)
    || !isNullableCount(postgresql.valid_embeddings)
    || !isNullableCount(postgresql.missing_or_incompatible_embeddings)
    || (
      postgresql.embedding_coverage_percent !== null
      && (typeof postgresql.embedding_coverage_percent !== "number"
        || !Number.isFinite(postgresql.embedding_coverage_percent)
        || postgresql.embedding_coverage_percent < 0
        || postgresql.embedding_coverage_percent > 100)
    )
    || !isStringArrayOrNull(postgresql.observed_embedding_model_ids)
    || !isDimensionArrayOrNull(postgresql.observed_embedding_dimensions)
  ) {
    throw new Error("Admin API returned invalid PostgreSQL monitoring metrics.");
  }
  return overview as unknown as AdminOverview;
}

export function validateRefreshHistory(value: unknown): RefreshJob[] {
  const history = requireArray(value, "refresh history");
  for (const item of history) {
    const job = requireRecord(item, "refresh job");
    if (typeof job.job_id !== "string" || typeof job.status !== "string") {
      throw new Error("Admin API returned an incomplete refresh job.");
    }
    requireArray(job.stages, "refresh stages");
  }
  return history as unknown as RefreshJob[];
}

async function adminRequest<T>(
  token: string,
  path: string,
  options: RequestInit = {},
): Promise<T> {
  let response: Response;
  const controller = new AbortController();
  let timedOut = false;
  const timeout = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, 10_000);
  const abortFromCaller = () => controller.abort();
  options.signal?.addEventListener("abort", abortFromCaller, { once: true });
  try {
    response = await fetch(`${apiBase()}${path}`, {
      ...options,
      signal: controller.signal,
      headers: {
        Accept: "application/json",
        Authorization: `Bearer ${token}`,
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers ?? {}),
      },
    });
  } catch {
    if (timedOut) {
      throw new AdminApiError(
        "The Admin API request timed out. Check the job status before retrying.",
        "timeout",
      );
    }
    if (!options.signal?.aborted) {
      throw new AdminApiError(
        "Admin API is temporarily unavailable. Check the connection and try again.",
        "temporarily_unavailable",
      );
    }
    throw new DOMException("The Admin API request was cancelled.", "AbortError");
  } finally {
    window.clearTimeout(timeout);
    options.signal?.removeEventListener("abort", abortFromCaller);
  }
  if (response.status === 401) {
    throw new AdminApiError(
      "Admin authentication failed. Lock the dashboard and sign in again.",
      "authentication",
      response.status,
    );
  }
  if (response.status === 409) {
    throw new AdminApiError(
      "A refresh is already active. Monitor that job before starting another.",
      "conflict",
      response.status,
    );
  }
  if (response.status === 503) {
    throw new AdminApiError(
      "Admin monitoring is temporarily unavailable. Try again shortly.",
      "temporarily_unavailable",
      response.status,
    );
  }
  if (response.status === 429) {
    throw new AdminApiError(
      "Admin authentication is temporarily throttled. Wait before retrying.",
      "authentication",
      response.status,
    );
  }
  if (!response.ok) {
    throw new AdminApiError(
      `Admin API returned HTTP ${response.status}.`,
      "request",
      response.status,
    );
  }
  return await response.json() as T;
}

export async function getAdminOverview(token: string): Promise<AdminOverview> {
  return validateAdminOverview(await adminRequest<unknown>(token, "/api/admin/overview"));
}

export async function getRefreshHistory(token: string): Promise<RefreshJob[]> {
  return validateRefreshHistory(await adminRequest<unknown>(token, "/api/admin/refresh/history"));
}

export async function getRefreshJob(
  token: string,
  jobId: string,
  signal?: AbortSignal,
): Promise<RefreshJob> {
  const job = await adminRequest<unknown>(
    token,
    `/api/admin/refresh/${encodeURIComponent(jobId)}`,
    { signal },
  );
  return validateRefreshHistory([job])[0];
}

export function startRefresh(token: string, mode: "smoke" | "full" | "resume", publish: boolean): Promise<RefreshJob> {
  return adminRequest(token, "/api/admin/refresh", {
    method: "POST",
    body: JSON.stringify({ mode, publish }),
  });
}
