import { useEffect, useState } from "react";
import { AdminPage } from "./admin/AdminPage";
import { ChatPage } from "./pages/ChatPage";
import { routeFromHash, type AppRoute } from "./utils/hashNavigation";

export default function App() {
  const [route, setRoute] = useState<AppRoute>(() => routeFromHash(window.location.hash));

  useEffect(() => {
    const handleHashChange = () => setRoute(routeFromHash(window.location.hash));
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  if (route === "admin") {
    return <AdminPage />;
  }
  return <ChatPage />;
}
