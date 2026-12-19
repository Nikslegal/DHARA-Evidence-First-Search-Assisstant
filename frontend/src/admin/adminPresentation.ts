export type DashboardState =
  | "loading"
  | "success"
  | "empty"
  | "temporarily_unavailable"
  | "error";

export type DataAvailability =
  | "available"
  | "not_configured"
  | "not_connected"
  | "unavailable"
  | "temporarily_unavailable"
  | "loading"
  | "error";

export function dashboardState(
  loading: boolean,
  error: string,
  hasData: boolean,
  temporarilyUnavailable = false,
): DashboardState {
  if (loading && !hasData) return "loading";
  if (error) return temporarilyUnavailable ? "temporarily_unavailable" : "error";
  return hasData ? "success" : "empty";
}

export function dataAvailability(
  status: string | undefined,
  options: { loading?: boolean; temporarilyUnavailable?: boolean; error?: boolean } = {},
): DataAvailability {
  if (options.loading) return "loading";
  if (options.temporarilyUnavailable) return "temporarily_unavailable";
  if (options.error) return "error";
  if (status === "connected" || status === "available") return "available";
  if (status === "not_configured") return "not_configured";
  if (status === "not_connected") return "not_connected";
  if (status === "unavailable") return "unavailable";
  return "error";
}

export function availabilityLabel(state: DataAvailability): string {
  switch (state) {
    case "available":
      return "Available";
    case "not_configured":
      return "Not configured";
    case "not_connected":
      return "Not connected";
    case "unavailable":
      return "Unavailable";
    case "temporarily_unavailable":
      return "Temporarily unavailable";
    case "loading":
      return "Loading";
    case "error":
      return "Error";
  }
}

export function displayMetric(
  value: number | null,
  state: DataAvailability,
): number | string {
  if (state !== "available") return availabilityLabel(state);
  return value === null ? "Unavailable" : value;
}

export function embeddingCoverageLabel(
  coveragePercent: number | null,
  eligibleChunks: number | null,
  state: DataAvailability,
): string {
  if (state !== "available") return availabilityLabel(state);
  if (eligibleChunks === 0) return "Not applicable";
  if (coveragePercent === null) return "Not recorded";
  return `${coveragePercent.toFixed(2)}%`;
}

export function observedEmbeddingValuesLabel(
  values: readonly (string | number)[] | null,
  state: DataAvailability,
): string {
  if (state !== "available") return availabilityLabel(state);
  return values?.length ? values.join(", ") : "Not recorded";
}

export function postgresqlMetricsAvailability(
  connectionStatus: "connected" | "disconnected" | "not_configured" | undefined,
  metricsStatus: "available" | "unavailable" | "schema_error" | "query_error" | undefined,
): DataAvailability {
  if (connectionStatus === "not_configured") return "not_configured";
  if (connectionStatus === "disconnected") return "not_connected";
  if (connectionStatus !== "connected") return "error";
  if (metricsStatus === "available") return "available";
  if (metricsStatus === "unavailable") return "unavailable";
  return "error";
}

export function postgresqlMetricsStatusLabel(
  metricsStatus: "available" | "unavailable" | "schema_error" | "query_error",
): string {
  if (metricsStatus === "schema_error") return "Schema unavailable";
  if (metricsStatus === "query_error") return "Monitoring query failed";
  return availabilityLabel(metricsStatus === "available" ? "available" : "unavailable");
}

export function recordedTimestampLabel(
  value: string | null,
  format: (timestamp: string) => string,
): string {
  return value ? format(value) : "Not recorded";
}

export function crawlFailureSummaryLabel(reasonCount: number): string {
  if (reasonCount === 0) return "No failure reasons recorded.";
  return reasonCount === 1 ? "Failure reason" : "Failure reasons";
}

export function isEmptyOverview(overview: {
  health: {
    sqlite_crawl_store:
      | "connected"
      | "not_connected"
      | "not_configured"
      | "unavailable";
  };
  total_documents: number | null;
  total_chunks: number | null;
  crawl: { total_discovered_urls: number | null };
  index: { documents_scanned: number | null; total_chunks: number | null };
} | null): boolean {
  if (!overview || overview.health.sqlite_crawl_store !== "connected") return false;
  return overview.total_documents === 0
    && overview.total_chunks === 0
    && overview.crawl.total_discovered_urls === 0
    && overview.index.documents_scanned === 0
    && overview.index.total_chunks === 0;
}
