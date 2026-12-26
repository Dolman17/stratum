import { post } from "@/lib/api";
/** Prepare a job for the local model and start it. Nothing leaves this server. */
export async function runLocal(body: Record<string, unknown>) {
  const made = await post("/ai/jobs", undefined, { provider: "local", ...body } as never);
  await post("/ai/jobs/{id}/submit", { id: made.job.id }, undefined, made.job.version);
  return made.job.id;
}
