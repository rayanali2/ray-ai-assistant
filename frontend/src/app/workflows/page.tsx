import Link from "next/link";

import { DashboardProvider } from "@/components/dashboard-context";
import { PageHeader } from "@/components/page-header";
import { getDashboard, getHealth, getJobs, getWorkflows } from "@/lib/api";

import { JobsView } from "./jobs-view";
import { WorkflowsView } from "./workflows-view";

export const dynamic = "force-dynamic";

export default async function WorkflowsPage() {
  const [health, dashboard, workflows, jobs] = await Promise.all([
    getHealth(),
    getDashboard().catch(() => null),
    getWorkflows().catch(() => []),
    getJobs().catch(() => null),
  ]);

  if (dashboard === null) {
    return <BackendUnavailable health={health} />;
  }

  return (
    <DashboardProvider health={health} user={dashboard.user}>
      <main className="mx-auto max-w-5xl p-6">
        <PageHeader title="Workflows" />
        <JobsView jobs={jobs} />
        <WorkflowsView workflows={workflows} />
      </main>
    </DashboardProvider>
  );
}

function BackendUnavailable({ health }: { health: { status: string } | null }) {
  return (
    <main className="flex h-screen flex-col items-center justify-center gap-4 text-center">
      <span className="wordmark">Ray</span>
      <p className="text-hud-text">Ray&apos;s backend is not reachable.</p>
      <p className="text-xs text-hud-muted">
        {health === null
          ? "No response from the API. Check RAY_API_URL."
          : "API is up but the request was rejected — check RAY_API_TOKEN matches the backend."}
      </p>
      <Link href="/" className="text-sm text-hud-accent hover:underline">
        Back to dashboard
      </Link>
    </main>
  );
}
