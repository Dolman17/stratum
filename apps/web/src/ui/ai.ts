import { post } from "@/lib/api";
import { useGet, useSession } from "@/lib/data";

/** Which AI the buttons use. Only the owner may use an outside provider. */
export function useAiProvider() {
  const { owner } = useSession();
  const chosen = useGet("/ai/budget").data?.default_provider;
  return owner ? chosen : "local";
}

/** The message after an AI button. An outside request has not gone anywhere yet: the owner must approve its exact text. */
export function useAiDone(local: string) {
  const provider = useAiProvider();
  return !provider ? "Started. See the AI workbench" : provider === "local" ? local : "Not sent yet. Open the AI workbench to read and approve the exact text";
}

/** Prepare a job for the AI chosen in Settings and submit it. */
export async function runAi(body: Record<string, unknown>) {
  const made = await post("/ai/jobs", undefined, { provider: "default", ...body } as never);
  await post("/ai/jobs/{id}/submit", { id: made.job.id }, undefined, made.job.version);
  return made.job.id;
}
