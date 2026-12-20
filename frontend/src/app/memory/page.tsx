import { MemoryManager } from "@/components/memory-manager";
import { PageHeader } from "@/components/page-header";

export const dynamic = "force-dynamic";

export default function MemoryPage() {
  return (
    <main className="mx-auto min-h-screen max-w-5xl p-6">
      <PageHeader title="Memory" />
      <div className="flex max-w-4xl flex-col gap-4">
        <MemoryManager />
      </div>
    </main>
  );
}
