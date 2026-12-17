export type DashboardState = "loading" | "success" | "empty" | "error";

export function dashboardState(
  loading: boolean,
  error: string,
  hasData: boolean,
): DashboardState {
  if (loading && !hasData) return "loading";
  if (error) return "error";
  return hasData ? "success" : "empty";
}

export function isEmptyOverview(overview: {
  total_documents: number;
  total_chunks: number;
  crawl: { total_discovered_urls: number };
  index: { documents_scanned: number; total_chunks: number };
} | null): boolean {
  if (!overview) return false;
  return overview.total_documents === 0
    && overview.total_chunks === 0
    && overview.crawl.total_discovered_urls === 0
    && overview.index.documents_scanned === 0
    && overview.index.total_chunks === 0;
}
