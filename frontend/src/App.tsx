import { useCallback, useEffect, useState } from "react";
import { apiClient } from "./api/client";
import { AppShell, type AppRoute } from "./components/AppShell";
import { ErrorBoundary } from "./components/ErrorBoundary";
import type {
  DumpStatusResponse,
  HealthResponse,
  IssueDraft,
  WorkbenchLaunchPayload,
} from "./types/gcd";
import { CaptureView } from "./views/CaptureView";
import { CollectionView } from "./views/CollectionView";
import { DashboardView } from "./views/DashboardView";
import { WorkbenchView } from "./views/WorkbenchView";

function routeFromPathname(pathname: string): AppRoute {
  if (pathname.startsWith("/collection")) return "collection";
  if (pathname.startsWith("/workbench")) return "workbench";
  if (pathname.startsWith("/capture")) return "capture";
  return "dashboard";
}

function pathForRoute(route: AppRoute): string {
  if (route === "collection") return "/collection";
  if (route === "workbench") return "/workbench";
  if (route === "capture") return "/capture";
  return "/";
}

export function App() {
  const [route, setRoute] = useState<AppRoute>(() =>
    routeFromPathname(window.location.pathname),
  );
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [dumpStatus, setDumpStatus] = useState<DumpStatusResponse | null>(null);
  const [offlinePreview, setOfflinePreview] = useState(false);
  const [workbenchPayload, setWorkbenchPayload] =
    useState<WorkbenchLaunchPayload | null>(null);

  const checkHealth = useCallback(async () => {
    try {
      const res = await apiClient.getHealth();
      setHealth(res);
      setOfflinePreview(false);
      apiClient
        .getDumpStatus()
        .then((status) => setDumpStatus(status))
        .catch(() => {});
    } catch {
      setHealth(null);
      setDumpStatus(null);
      setOfflinePreview(true);
    }
  }, []);

  useEffect(() => {
    void checkHealth();
  }, [checkHealth]);

  useEffect(() => {
    const onPopState = () => {
      setRoute(routeFromPathname(window.location.pathname));
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigate = useCallback((next: AppRoute) => {
    setRoute(next);
    const targetPath = pathForRoute(next);
    if (window.location.pathname !== targetPath) {
      window.history.pushState({}, "", targetPath);
    }
  }, []);

  const handleOpenWorkbenchFromDashboard = (
    draft: IssueDraft,
    sourceLabel?: string,
  ) => {
    setWorkbenchPayload({ draft, sourceLabel });
    navigate("workbench");
  };

  const handleLaunchWorkbenchFromCapture = (payload: WorkbenchLaunchPayload) => {
    setWorkbenchPayload(payload);
    navigate("workbench");
  };

  return (
    <AppShell
      activeRoute={route}
      onNavigate={navigate}
      health={health}
      dumpStatus={dumpStatus}
      offlinePreview={offlinePreview}
      onRetryConnection={() => void checkHealth()}
    >
      {route === "dashboard" && (
        <ErrorBoundary title="Completeness Dashboard Error">
          <DashboardView
            offlinePreview={offlinePreview}
            onOpenWorkbench={handleOpenWorkbenchFromDashboard}
            onBackendReachable={() => setOfflinePreview(false)}
          />
        </ErrorBoundary>
      )}

      {route === "collection" && (
        <ErrorBoundary title="My Collection Parity Error">
          <CollectionView
            offlinePreview={offlinePreview}
            onOpenWorkbench={handleOpenWorkbenchFromDashboard}
          />
        </ErrorBoundary>
      )}

      {route === "workbench" && (
        <ErrorBoundary title="Guided Indexing Studio Error">
          <WorkbenchView
            initialPayload={workbenchPayload}
            offlinePreview={offlinePreview}
          />
        </ErrorBoundary>
      )}

      {route === "capture" && (
        <ErrorBoundary title="Mobile Capture Flow Error">
          <CaptureView
            offlinePreview={offlinePreview}
            onLaunchWorkbench={handleLaunchWorkbenchFromCapture}
          />
        </ErrorBoundary>
      )}
    </AppShell>
  );
}

export default App;
