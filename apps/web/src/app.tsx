import { useQueryClient } from "@tanstack/react-query";
import { Component, lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ApiError, get, setCsrf, whenSignedOut } from "./lib/api";
import { Session, useSession, type Me } from "./lib/data";
import { desktop, type DesktopInfo } from "./lib/desktop";
import { DesktopSetup, SetUpMfa, SignIn } from "./screens/auth";
import { Shell } from "./screens/shell";
import { Btn, Empty, Failed, Loading, Page } from "./ui/kit";

const screen = <K extends string>(load: () => Promise<Record<K, React.ComponentType>>, name: K) => lazy(async () => ({ default: (await load())[name] }));
const MyDay = screen(() => import("./screens/my-day"), "MyDay");
const Intake = screen(() => import("./screens/intake"), "Intake");
const Matters = screen(() => import("./screens/matters"), "Matters");
const Matter = screen(() => import("./screens/matter"), "Matter");
const Calendar = screen(() => import("./screens/calendar"), "Calendar");
const Meetings = screen(() => import("./screens/meetings"), "Meetings");
const Meeting = screen(() => import("./screens/meeting"), "Meeting");
const Panel = screen(() => import("./screens/meeting"), "PrivatePanel");
const Clients = screen(() => import("./screens/clients"), "Clients");
const Documents = screen(() => import("./screens/documents"), "Documents");
const DocumentEditor = screen(() => import("./screens/document"), "DocumentEditor");
const SourceView = screen(() => import("./screens/source"), "SourceView");
const Knowledge = screen(() => import("./screens/knowledge"), "Knowledge");
const Time = screen(() => import("./screens/time"), "Time");
const Cpd = screen(() => import("./screens/cpd"), "Cpd");
const Settings = screen(() => import("./screens/settings"), "Settings");
const Workbench = screen(() => import("./screens/workbench"), "Workbench");
const Approvals = screen(() => import("./screens/approvals"), "Approvals");
const Device = screen(() => import("./screens/approvals"), "Device");

class Boundary extends Component<{ children: ReactNode; at: string }, { error: unknown; at: string }> {
  state = { error: null as unknown, at: this.props.at };
  static getDerivedStateFromError = (error: unknown) => ({ error });
  static getDerivedStateFromProps = (props: { at: string }, state: { at: string }) => (props.at === state.at ? null : { error: null, at: props.at });
  render() {
    return this.state.error ? <Page title="This screen could not be shown"><Failed error={this.state.error} retry={() => window.location.reload()} /></Page> : this.props.children;
  }
}

export function App() {
  const [me, setMe] = useState<Me | null | undefined>();
  const [failed, setFailed] = useState<unknown>(null);
  const [info, setInfo] = useState<DesktopInfo | null>(null);
  const cache = useQueryClient();
  const refresh = useCallback(async () => {
    try {
      const found = await desktop.start();
      setInfo(found);
      if (found && (!found.host || !found.signed_in)) return setMe(null);
      const now = await get("/auth/me");
      setCsrf(now.csrf_token);
      setFailed(null);
      setMe(now);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) { desktop.forget(); setMe(null); } else setFailed(e);
    }
  }, []);
  useEffect(() => {
    whenSignedOut(() => { cache.clear(); desktop.forget(); setMe(null); });
    void refresh();
  }, [refresh, cache]);
  useEffect(() => {
    const theme = me?.preferences.theme as string | undefined;
    if (theme) { document.documentElement.dataset.theme = theme; localStorage.setItem("theme", theme); }
  }, [me]);

  if (failed && !me) return <main className="mx-auto max-w-lg p-8"><h1 className="mb-2">Stratum</h1><Failed error={failed} retry={() => refresh()} /></main>;
  if (me === undefined) return <Loading what="Opening Stratum" />;
  if (me === null) return desktop.available ? <DesktopSetup info={info} done={refresh} /> : <SignIn done={refresh} />;
  if (me.mfa_required && !me.mfa_enabled) return <SetUpMfa done={refresh} />;
  return <Session.Provider value={{ me, refresh }}><Screens /></Session.Provider>;
}

function OwnerOnly({ children }: { children: ReactNode }) {
  return useSession().owner ? children : <Page title="Owner only"><Empty>Only the owner of this Stratum installation can open this screen.</Empty></Page>;
}

function Screens() {
  const { pathname } = useLocation();
  if (pathname === "/panel") return <Suspense fallback={<Loading />}><Panel /></Suspense>;
  return (
    <Shell>
      <Boundary at={pathname}>
        <Suspense fallback={<Loading />}>
          <Routes>
            <Route path="/" element={<MyDay />} />
            <Route path="/intake/:id?" element={<Intake />} />
            <Route path="/advisory" element={<Matters key="advisory" />} />
            <Route path="/cases" element={<Matters key="cases" />} />
            <Route path="/assignments" element={<Matters key="assignments" />} />
            <Route path="/matters/:id" element={<Matter />} />
            <Route path="/calendar" element={<Calendar />} />
            <Route path="/meetings" element={<Meetings />} />
            <Route path="/meetings/:id" element={<Meeting />} />
            <Route path="/clients/:id?" element={<Clients />} />
            <Route path="/documents" element={<Documents />} />
            <Route path="/documents/:id" element={<DocumentEditor />} />
            <Route path="/sources/:id" element={<SourceView />} />
            <Route path="/knowledge" element={<Knowledge />} />
            <Route path="/time" element={<Time />} />
            <Route path="/cpd" element={<Cpd />} />
            <Route path="/ai/:id?" element={<Workbench />} />
            <Route path="/approvals" element={<OwnerOnly><Approvals /></OwnerOnly>} />
            <Route path="/device" element={<Device />} />
            <Route path="/settings/:part?" element={<Settings />} />
            <Route path="/my-day" element={<Navigate to="/" replace />} />
            <Route path="*" element={<Page title="Page not found"><Empty action={<Btn onClick={() => history.back()}>Go back</Btn>}>There is no screen at this address.</Empty></Page>} />
          </Routes>
        </Suspense>
      </Boundary>
    </Shell>
  );
}
