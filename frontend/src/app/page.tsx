import { HomeSession } from "@/components/chat-session";
import {
  getDashboard,
  getHealth,
  getRecentConversation,
  type DashboardSummary,
  type Health,
} from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function HomePage({ searchParams }: { searchParams: Promise<{ conversation?: string | string[]; resume?: string }> }) {
  const { conversation: wanted, resume } = await searchParams;
  const named = typeof wanted === "string" ? wanted : undefined;
  const [health, dashboard, conversation] = await Promise.all([
    getHealth(),
    safeDashboard(),
    !named && resume === "new" ? null : getRecentConversation(named ?? resume),
  ]);

  if (dashboard === null) return <BackendUnavailable health={health} />;

  return (
    <HomeSession health={health} user={dashboard.user} restored={conversation}
      reading={named !== undefined && conversation !== null} />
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
