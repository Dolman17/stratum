/** The bridge to the Windows app. In a browser every call is a no-op, and capture controls explain why they are missing. */
import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

export type Device = { id: string; name: string; kind: "microphone" | "loopback"; is_default: boolean };
export type CaptureStatus = {
  state: "idle" | "recording" | "paused" | "finishing" | "uploading" | "failed"; meeting_id: string | null; elapsed_ms: number; pending_bytes: number; uploaded_bytes: number;
  free_disk_bytes: number; low_disk: boolean; message: string | null; levels: { microphone: number; loopback: number };
};
export type Spool = { upload_key: string; meeting_id: string; track: string; started_at: string; bytes: number; complete: boolean };
/** Sent when a shortcut is pressed in any program, or a tray command is used. */
export type Pressed = { action: string; ok: boolean; message: string | null };
export type DesktopInfo = { host: string; signed_in: boolean; unsigned_build: boolean; screen_share_protection: boolean; version: string };

const available = isTauri();
let host = "";
let cached: { value: string; until: number } | null = null;

export const desktop = {
  available,
  base: () => host,
  async start(): Promise<DesktopInfo | null> {
    if (!available) return null;
    const info = await invoke<DesktopInfo>("app_info");
    host = info.host;
    return info;
  },
  async token(): Promise<string | null> {
    if (!available || !host) return null;
    if (cached && cached.until > Date.now()) return cached.value;
    const value = await invoke<string | null>("access_token");
    cached = value ? { value, until: Date.now() + 60_000 } : null;
    return value;
  },
  forget: () => void (cached = null),
  call: <T>(command: string, args?: Record<string, unknown>) => (available ? invoke<T>(command, args) : Promise.reject(new Error("This needs the Stratum Windows app"))),
  on: async <T>(event: string, handler: (payload: T) => void) => (available ? listen<T>(event, (e) => handler(e.payload)) : () => {}),
};
