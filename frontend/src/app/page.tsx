import { DashboardProvider } from "@/components/dashboard-context";
import { Stage } from "@/components/stage";
import {
  getDashboard,
  getHealth,
  getRecentConversation,
  type DashboardSummary,
  type Health,
} from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const [health, dashboard, conversation] = await Promise.all([
    getHealth(),
    safeDashboard(),
    getRecentConversation(),
  ]);

  if (dashboard === null) return <BackendUnavailable health={health} />;

  return (
    <DashboardProvider health={health} user={dashboard.user}>
      <Stage restored={conversation} />
    </DashboardProvider>
  );
}

async function safeDashboard(): Promise<DashboardSummary | null> {
  try {
    return await getDashboard();
  } catch {
    return null;
  }
}

function BackendUnavailable({ health }: { health: Health | null }) {
  return (
    <main className="unavailable">
      <span className="wordmark">Ray</span>
      <p>Ray&apos;s backend is not answering.</p>
      <p>
        {health === null
          ? <>Start everything with <code>scripts/ray start</code>.</>
          : <>It is running but refused the request. Check that RAY_API_TOKEN is the same for both halves.</>}
      </p>
    </main>
  );
}
