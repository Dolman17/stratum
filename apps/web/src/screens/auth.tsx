import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, post } from "@/lib/api";
import { explain } from "@/lib/data";
import { desktop, type DesktopInfo } from "@/lib/desktop";
import { Form } from "@/ui/form";
import { Btn, Failed, Loading, Note } from "@/ui/kit";

const Frame = ({ title, children, plain }: { title: string; children: ReactNode; plain?: boolean }) => plain ? <div><h3 className="mb-3">{title}</h3>{children}</div> : (
  <main className="grid min-h-full place-items-center p-6">
    <div className="w-full max-w-[400px]">
      <img src="/icon.svg" alt="" className="mb-5 h-10 w-10" />
      <h1 className="mb-4">{title}</h1>
      {children}
    </div>
  </main>
);

export function SignIn({ done }: { done: () => Promise<unknown> }) {
  const [needCode, setNeed] = useState(false);
  const [error, setError] = useState("");
  return (
    <Frame title="Sign in to Stratum">
      {error && <div role="alert" className="mb-4"><Note bad>{error}</Note></div>}
      <Form
        action="Sign in"
        fields={[
          { name: "email", type: "email", required: true, autoComplete: "username" },
          { name: "password", type: "password", required: true, autoComplete: "current-password" },
          { name: "code", label: "Authenticator or recovery code", required: true, autoComplete: "one-time-code", when: () => needCode },
        ]}
        save={async (v) => {
          setError("");
          try {
            await post("/auth/login", undefined, { email: v.email, password: v.password, code: v.code ?? null });
            await done();
          } catch (e) {
            if (e instanceof ApiError && e.code === "mfa_required") setNeed(true);
            else setError(explain(e));
          }
        }}
      />
    </Frame>
  );
}

export function SetUpMfa({ done, plain }: { done: () => Promise<unknown>; plain?: boolean }) {
  const [enrol, setEnrol] = useState<{ qr_svg: string; secret: string } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const asked = useRef(false); // Asking twice would replace the key that is on screen.
  const ask = () => { setError(null); return post("/auth/mfa/enrol").then(setEnrol, setError); };
  useEffect(() => { if (!asked.current) { asked.current = true; void ask(); } }, []);
  if (codes) return <Frame plain={plain} title="Keep your recovery codes"><RecoveryCodes codes={codes} /><Btn kind="primary" className="mt-5" onClick={done}>I have stored these codes</Btn></Frame>;
  return (
    <Frame plain={plain} title="Set up two-step sign-in">
      {error ? <Failed error={error} retry={ask} /> : !enrol ? <Loading what="Creating your key" /> : (
        <>
          <p className="mb-4">Scan this code with an authenticator app, then enter the six digits that it shows.</p>
          <img alt="QR code for your authenticator app" className="mb-3 h-48 w-48 rounded bg-white p-2" src={`data:image/svg+xml;utf8,${encodeURIComponent(enrol.qr_svg)}`} />
          <p className="mb-4 text-muted">Cannot scan? Enter this key: <code className="font-mono text-ink break-all">{enrol.secret}</code></p>
          <Form action="Turn on" fields={[{ name: "code", label: "Six-digit code", required: true, autoComplete: "one-time-code" }]} save={async (v) => setCodes((await post("/auth/mfa/verify", undefined, { code: v.code })).recovery_codes)} />
        </>
      )}
    </Frame>
  );
}
export const RecoveryCodes = ({ codes }: { codes: string[] }) => (
  <>
    <p className="mb-3">Each code signs you in once if you lose your authenticator. They are not shown again. Store them in a password manager.</p>
    <ul className="panel grid grid-cols-2 gap-x-6 gap-y-1 p-4 font-mono">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
  </>
);

/** First run of the Windows app: choose the server, then approve this computer from the browser. */
export function DesktopSetup({ info, done }: { info: DesktopInfo | null; done: () => Promise<unknown> }) {
  const [code, setCode] = useState<string | null>(null);
  const [error, setError] = useState("");
  const start = async () => {
    setError("");
    try {
      setCode(await desktop.call<string>("sign_in_start"));
      await desktop.call("sign_in_wait");
      desktop.forget();
      await done();
    } catch (e) { setCode(null); setError(String(e instanceof Error ? e.message : e)); }
  };
  return (
    <Frame title={info?.host ? "Connect this computer" : "Choose your Stratum server"}>
      {error && <div role="alert" className="mb-4"><Note bad>{error}</Note></div>}
      {info?.unsigned_build && <div className="mb-4"><Note>This is an unsigned development build. Windows may warn you about it.</Note></div>}
      {code ? (
        <><p>In your browser, open <strong>{info?.host}/device</strong> and enter this code:</p><p className="my-4 font-mono text-3xl">{code}</p><Loading what="Waiting for approval" /></>
      ) : info?.host ? (
        <div className="flex flex-col items-start gap-4"><p>Server: {info.host}</p><div className="flex gap-2"><Btn kind="primary" onClick={start}>Get a code</Btn><Btn onClick={async () => { await desktop.call("set_host", { host: "" }); await done(); }}>Change server</Btn></div></div>
      ) : (
        <Form action="Save server" fields={[{ name: "host", label: "Server address", type: "url", required: true, placeholder: "https://stratum.your-tailnet.ts.net", hint: "It must use HTTPS with a certificate that Windows trusts." }]}
          save={async (v) => { try { await desktop.call("set_host", { host: v.host }); await done(); } catch (e) { setError(String(e instanceof Error ? e.message : e)); } }} />
      )}
    </Frame>
  );
}
