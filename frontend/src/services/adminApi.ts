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
    sqlite_crawl_store: "connected" | "not_connected" | "not_configured";
    postgresql: "connected" | "not_connected" | "not_configured";
  };
  crawl: {
    total_discovered_urls: number;
    successful_urls: number;
    failed_urls: number;
    skipped_urls: number;
    pending_urls: number;
    http_failure_summaries: Array<{ reason: string; count: number }>;
    last_crawl_timestamp: string | null;
  };
  index: {
    documents_scanned: number;
    documents_indexed: number;
    documents_reindexed: number;
    empty_documents: number;
    total_chunks: number;
    embedding_status: "connected" | "not_connected" | "unavailable" | "not_configured";
    indexing_timestamp: string | null;
  };
  total_documents: number;
  total_chunks: number;
  current_refresh_job: RefreshJob | null;
  last_successful_crawl: string | null;
  last_successful_indexing: string | null;
  last_successful_publishing: string | null;
  recent_failures: Array<{ reason: string; count: number }>;
};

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
  requireRecord(overview.index, "index statistics");
  requireArray(overview.recent_failures, "failure summary");
  if (typeof overview.total_documents !== "number" || typeof overview.total_chunks !== "number") {
    throw new Error("Admin API returned incomplete overview statistics.");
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

async function adminRequest<T>(token: string, path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${apiBase()}${path}`, {
    ...options,
    headers: {
      Accept: "application/json",
      Authorization: `Bearer ${token}`,
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers ?? {}),
    },
  });
  if (response.status === 401) throw new Error("Invalid admin credentials.");
  if (response.status === 503) throw new Error("Admin authentication or monitoring is unavailable.");
  if (response.status === 429) throw new Error("Too many authentication failures.");
  if (!response.ok) throw new Error(`Admin API returned HTTP ${response.status}.`);
  return await response.json() as T;
}

export async function getAdminOverview(token: string): Promise<AdminOverview> {
  return validateAdminOverview(await adminRequest<unknown>(token, "/api/admin/overview"));
}

export async function getRefreshHistory(token: string): Promise<RefreshJob[]> {
  return validateRefreshHistory(await adminRequest<unknown>(token, "/api/admin/refresh/history"));
}

export function startRefresh(token: string, mode: "smoke" | "full" | "resume", publish: boolean): Promise<RefreshJob> {
  return adminRequest(token, "/api/admin/refresh", {
    method: "POST",
    body: JSON.stringify({ mode, publish }),
  });
}
