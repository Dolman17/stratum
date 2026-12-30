import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { post } from "@/lib/api";
import { useGet, useToast } from "@/lib/data";
import { ApprovalCard } from "@/ui/approval";
import { Field, Form } from "@/ui/form";
import { Empty, Load, Page } from "@/ui/kit";

export function Approvals() {
  const [status, setStatus] = useState("pending");
  const q = useGet("/approvals", { status });
  return (
    <Page title="Approvals" sub="Nothing leaves Stratum until you approve the exact content here. The review of a hearing by Claude is approved on the hearing itself.">
      <div className="mb-5 max-w-60"><Field def={{ name: "status", label: "Show", required: true, options: ["pending", "approved", "used", "rejected", "expired"] }} value={status} onChange={(v) => setStatus(v as string)} /></div>
      <Load q={q} empty={<Empty>{status === "pending" ? "Nothing is waiting for your approval." : "There are no requests with this status."}</Empty>}>{(rows) => <div className="flex max-w-[880px] flex-col gap-4">{rows.map((a) => <ApprovalCard key={a.id} approval={a} />)}</div>}</Load>
    </Page>
  );
}

export function Device() {
  const toast = useToast();
  const go = useNavigate();
  const decide = (approve: boolean) => async (v: Record<string, unknown>) => { await post("/auth/device/decide", undefined, { user_code: v.user_code as string, approve }); toast(approve ? "Computer connected" : "Request declined"); go("/settings/account"); };
  return <Page title="Connect a computer" sub="Enter the code that the Stratum Windows app shows. Only do this for a computer in front of you."><div className="max-w-sm"><Form action="Connect computer" fields={[{ name: "user_code", label: "Code", required: true, placeholder: "ABCD-EFGH" }]} save={decide(true)} /></div></Page>;
}
