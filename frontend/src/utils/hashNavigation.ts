export type AppRoute = "chat" | "admin";

export function routeFromHash(hash: string): AppRoute {
  return hash === "#/admin" ? "admin" : "chat";
}
