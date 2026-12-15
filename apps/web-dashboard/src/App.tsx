import { useEffect, useMemo, useRef, useState } from "react";
import { Capacitor } from "@capacitor/core";
import { SpeechRecognition } from "@capacitor-community/speech-recognition";
import { User } from "oidc-client-ts";
import { authManager, oidcConfigured, OIDC_ROLE_CLAIM } from "./auth";
import { hasNativeDeviceCredential, pairNativeDevice, sendNativeDeviceHeartbeat } from "./nativeDevice";

type Role = "principal" | "teacher" | "admin";
type Preview = {
  preview_id: string;
  original_text: string;
  clarification_needed: string[];
  tasks: { task_id: string; title: string; description: string; requires_external_action: boolean }[];
};
type Task = {
  task_id: string;
  title: string;
  description: string;
  assignee: string | null;
  due_date_text: string | null;
  status: "pending" | "in_progress" | "completed" | "blocked";
};

const DEMO_TASKS: Task[] = [
  {
    task_id: "demo-task-science",
    title: "Prepare the science laboratory checklist",
    description: "Review equipment availability and record any items that need attention.",
    assignee: "teacher-demo",
    due_date_text: "Friday",
    status: "in_progress"
  },
  {
    task_id: "demo-task-timetable",
    title: "Review the weekly timetable",
    description: "Check class allocations and flag any timetable conflicts for the principal.",
    assignee: "teacher-demo",
    due_date_text: "Next Monday",
    status: "pending"
  },
  {
    task_id: "demo-task-library",
    title: "Update the library inventory",
    description: "Verify the sample inventory list and report missing or damaged entries.",
    assignee: "teacher-library",
    due_date_text: "This week",
    status: "blocked"
  }
];

type AuditEvent = {
  event_id: string;
  actor_id: string;
  actor_role: Role;
  action: string;
  resource_id: string;
  details: Record<string, unknown>;
  created_at: string;
};

type NotificationPreferences = {
  tenant_id: string;
  recipient_id: string;
  recipient_role: Role;
  task_assigned_in_app: boolean;
  updated_at: string;
};

type DeliveryChannel = "email" | "sms" | "whatsapp" | "push";
type ChannelConsent = {
  tenant_id: string;
  recipient_id: string;
  recipient_role: Role;
  channel: DeliveryChannel;
  enabled: boolean;
  consent_scope: string;
  consent_granted_at: string | null;
  updated_at: string;
};

const channelScopes: Record<DeliveryChannel, string> = {
  email: "task-assignment-email",
  sms: "task-assignment-sms",
  whatsapp: "task-assignment-whatsapp",
  push: "task-assignment-push"
};

type DeliveryMetrics = {
  counts: Record<"queued" | "sending" | "retrying" | "delivered" | "failed" | "cancelled", number>;
  due_now: number;
  last_updated_at: string | null;
  scope: "tenant" | "recipient";
  provider_connected: boolean;
};

type Notification = {
  notification_id: string;
  category: string;
  title: string;
  message: string;
  resource_id: string;
  delivery_status: "in_app_available" | string;
  created_at: string;
  read_at: string | null;
};

type Device = {
  device_id: string;
  name: string;
  platform: string;
  capabilities: string[];
  state: "online" | "idle" | "offline";
  paired_by: string;
  paired_at: string;
  last_seen_at: string | null;
  connection_status: "fresh" | "stale" | "never_seen";
  printer_status: { printer_name: string; status: string; jobs_waiting: number; is_default: boolean }[];
  battery_status: { level_percent: number; is_charging: boolean } | null;
  revoked_at: string | null;
};

type VoiceRecognition = {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  continuous: boolean;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
};
type VoiceRecognitionConstructor = new () => VoiceRecognition;

const API = import.meta.env.VITE_API_URL || (Capacitor.isNativePlatform() ? "" : "http://127.0.0.1:8000");
const DEFAULT_DEMO_MODE = import.meta.env.VITE_DEMO_MODE === "true";

export default function App() {
  const [demoMode, setDemoMode] = useState(DEFAULT_DEMO_MODE);
  const [role, setRole] = useState<Role>("principal");
  const [actorId, setActorId] = useState("principal-demo");
  const [instruction, setInstruction] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [assignee, setAssignee] = useState("");
  const [deadline, setDeadline] = useState("");
  const [tasks, setTasks] = useState<Task[]>(demoMode ? DEMO_TASKS : []);
  const [auditEvents, setAuditEvents] = useState<AuditEvent[]>([]);
  const [auditBusy, setAuditBusy] = useState(false);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [notificationPreferences, setNotificationPreferences] = useState<NotificationPreferences | null>(null);
  const [channelConsents, setChannelConsents] = useState<ChannelConsent[]>([]);
  const [deliveryMetrics, setDeliveryMetrics] = useState<DeliveryMetrics | null>(null);
  const [notificationTenantId, setNotificationTenantId] = useState("");
  const [notificationBusy, setNotificationBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [voiceLanguage, setVoiceLanguage] = useState("en-IN");
  const [listening, setListening] = useState(false);
  const [voiceStatus, setVoiceStatus] = useState("");
  const [devices, setDevices] = useState<Device[]>([]);
  const [pairingCode, setPairingCode] = useState("");
  const [deviceBusy, setDeviceBusy] = useState(false);
  const [deviceNotice, setDeviceNotice] = useState("");
  const [oidcUser, setOidcUser] = useState<User | null>(null);
  const [authReady, setAuthReady] = useState(demoMode);
  const [mobilePairCode, setMobilePairCode] = useState("");
  const [mobilePaired, setMobilePaired] = useState(false);
  const [mobileBusy, setMobileBusy] = useState(false);
  const [mobileNotice, setMobileNotice] = useState("");
  const voiceRecognizer = useRef<VoiceRecognition | null>(null);

  const headers = useMemo<Record<string, string>>(() => {
    const result: Record<string, string> = { "Content-Type": "application/json" };
    if (demoMode) {
      result["X-Actor-Id"] = actorId;
      result["X-Actor-Role"] = role;
    } else if (oidcUser?.access_token) {
      result.Authorization = `Bearer ${oidcUser.access_token}`;
    }
    return result;
  }, [actorId, role, oidcUser]);

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const requestHeaders = new Headers(headers);
    if (init.headers) {
      new Headers(init.headers).forEach((value, key) => requestHeaders.set(key, value));
    }
    const response = await fetch(API + path, {
      ...init,
      headers: requestHeaders
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body as T;
  }

  async function refreshTasks() {
    if (demoMode) return;
    try {
      const result = await request<{ tasks: Task[] }>("/v1/tasks");
      setTasks(result.tasks);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load tasks.");
    }
  }

  async function refreshAudit() {
    if (demoMode || role === "teacher" || !oidcUser) { setAuditEvents([]); return; }
    setAuditBusy(true);
    try {
      const result = await request<{ events: AuditEvent[] }>("/v1/audit?limit=100");
      setAuditEvents(result.events);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load the audit log.");
    } finally {
      setAuditBusy(false);
    }
  }

  async function refreshNotifications() {
    if (demoMode || !oidcUser) { setNotifications([]); setNotificationPreferences(null); setChannelConsents([]); return; }
    try {
      const [inbox, settings, consents, deliveryStatus] = await Promise.all([
        request<{ notifications: Notification[] }>("/v1/notifications"),
        request<{ preferences: NotificationPreferences }>("/v1/notification-preferences"),
        request<{ tenant_id: string; consents: ChannelConsent[] }>("/v1/notification-channel-consents"),
        request<{ delivery_status: DeliveryMetrics }>("/v1/notification-delivery-status")
      ]);
      setNotifications(inbox.notifications);
      setNotificationPreferences(settings.preferences);
      setChannelConsents(consents.consents);
      setNotificationTenantId(consents.tenant_id);
      setDeliveryMetrics(deliveryStatus.delivery_status);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load notifications.");
    }
  }

  async function updateTaskNotificationPreference(enabled: boolean) {
    if (!notificationPreferences) return;
    setNotificationBusy(true);
    setError("");
    try {
      const result = await request<{ preferences: NotificationPreferences }>(
        "/v1/notification-preferences",
        { method: "PUT", body: JSON.stringify({ ...notificationPreferences, task_assigned_in_app: enabled }) }
      );
      setNotificationPreferences(result.preferences);
      setNotice(enabled ? "Task assignment notifications enabled." : "Task assignment notifications disabled.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update notification preferences.");
    } finally {
      setNotificationBusy(false);
    }
  }

  async function updateChannelConsent(channel: DeliveryChannel, enabled: boolean) {
    setNotificationBusy(true);
    setError("");
    try {
      const result = await request<{ consent: ChannelConsent }>(
        "/v1/notification-channel-consents",
        {
          method: "PUT",
          body: JSON.stringify({
            tenant_id: notificationTenantId,
            recipient_id: actorId,
            recipient_role: role,
            channel,
            enabled,
            consent_scope: channelScopes[channel]
          })
        }
      );
      setChannelConsents(current => [
        ...current.filter(item => item.channel !== channel),
        result.consent
      ]);
      setNotice(enabled
        ? channel.toUpperCase() + " task-assignment consent enabled."
        : channel.toUpperCase() + " task-assignment consent withdrawn.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update channel consent.");
    } finally {
      setNotificationBusy(false);
    }
  }

  async function markNotificationRead(notificationId: string) {
    setNotificationBusy(true);
    setError("");
    try {
      const result = await request<{ notification: Notification }>(
        `/v1/notifications/${notificationId}/read`, { method: "POST" }
      );
      setNotifications(current => current.map(item =>
        item.notification_id === notificationId ? result.notification : item
      ));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not mark notification as read.");
    } finally {
      setNotificationBusy(false);
    }
  }

  useEffect(() => {
    if (!demoMode && !oidcUser) return;
    void refreshTasks();
    void refreshNotifications();
    void refreshAudit();
  }, [role, actorId, oidcUser?.access_token, demoMode]);

  useEffect(() => {
    if (Capacitor.isNativePlatform()) {
      void hasNativeDeviceCredential().then(setMobilePaired).catch(() => setMobilePaired(false));
    }
  }, []);

  useEffect(() => {
    if (demoMode) { setAuthReady(true); return; }
    if (!authManager) { setAuthReady(true); return; }
    let active = true;
    void (async () => {
      try {
        const isCallback = window.location.pathname.endsWith("/auth/callback");
        const user = isCallback
          ? await authManager.signinRedirectCallback()
          : await authManager.getUser();
        if (!active) return;
        if (isCallback) window.history.replaceState({}, document.title, import.meta.env.BASE_URL);
        if (user && !user.expired) {
          setOidcUser(user);
          setActorId(user.profile.sub || "");
          const claim = user.profile[OIDC_ROLE_CLAIM] as unknown;
          const roleValue = Array.isArray(claim)
            ? claim.find(value => value === "admin" || value === "principal" || value === "teacher")
            : claim;
          if (roleValue === "admin" || roleValue === "principal" || roleValue === "teacher") {
            setRole(roleValue);
          } else {
            setRole("teacher");
            setError(`Your identity provider must include an allowed '${OIDC_ROLE_CLAIM}' claim (admin, principal, or teacher).`);
          }
        }
      } catch {
        if (active) setError("Sign-in could not be completed. Check the identity-provider redirect URI and try again.");
      } finally {
        if (active) setAuthReady(true);
      }
    })();
    return () => { active = false; };
  }, []);

  async function createPreview() {
    setBusy(true); setError(""); setNotice(""); setPreview(null);
    if (demoMode) {
      const lower = instruction.toLowerCase();
      const clarifications = lower.match(/print|send|share|email|notify/) ? ["Confirm the exact recipients and destination before distribution.", "Confirm the responsible person and deadline if either is required."] : ["Confirm the responsible person and deadline if either is required."];
      const result: Preview = { preview_id: crypto.randomUUID(), original_text: instruction.trim(), clarification_needed: clarifications, tasks: [{ task_id: crypto.randomUUID(), title: lower.match(/print|send|share|email|notify/) ? "Review and carry out requested distribution" : "Review and complete instruction", description: instruction.trim(), requires_external_action: Boolean(lower.match(/print|send|share|email|notify/)) }] };
      setPreview(result);
      setAnswers(Object.fromEntries(clarifications.map(item => [item, ""])));
      setNotice("Demo draft created. This preview runs locally in your browser.");
      setBusy(false);
      return;
    }
    try {
      const result = await request<Preview>("/v1/instructions/preview", {
        method: "POST", body: JSON.stringify({ text: instruction })
      });
      setPreview(result);
      setAnswers(Object.fromEntries(result.clarification_needed.map(item => [item, ""])));
      setNotice("Draft created. Review every clarification before approval.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create draft.");
    } finally { setBusy(false); }
  }

  async function approvePreview() {
    if (!preview) return;
    setBusy(true); setError(""); setNotice("");
    if (demoMode) {
      const task: Task = { task_id: preview.tasks[0].task_id, title: preview.tasks[0].title, description: preview.tasks[0].description, assignee: assignee || null, due_date_text: deadline || null, status: "pending" };
      setTasks(current => [task, ...current]);
      setPreview(null); setInstruction(""); setBusy(false);
      setNotice("Demo task created in this browser session only. No message was sent and no device was controlled.");
      return;
    }
    try {
      await request(`/v1/instructions/${preview.preview_id}/resolve`, {
        method: "POST",
        body: JSON.stringify({
          answers, assignee: assignee || null, due_date_text: deadline || null
        })
      });
      const result = await request<{ tasks: Task[] }>(
        `/v1/instructions/${preview.preview_id}/approve`, { method: "POST" }
      );
      setTasks(current => [...result.tasks, ...current]);
      setPreview(null);
      setInstruction("");
      setNotice("Instruction approved and tasks created.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Approval failed.");
    } finally { setBusy(false); }
  }

  async function refreshDevices() {
    if (!demoMode && !oidcUser) return;
    if (demoMode) {
      setDeviceNotice("Device registry is not connected in the public demo.");
      return;
    }
    setDeviceBusy(true);
    setError("");
    try {
      const result = await request<{ devices: Device[] }>("/v1/devices");
      setDevices(result.devices);
      setDeviceNotice("Device registry refreshed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load paired devices.");
    } finally {
      setDeviceBusy(false);
    }
  }

  async function issueDevicePairingCode() {
    if (demoMode) return;
    setDeviceBusy(true);
    setError("");
    setPairingCode("");
    try {
      const result = await request<{ pairing_code: string; expires_at: string }>(
        "/v1/devices/pairing-codes", { method: "POST" }
      );
      setPairingCode(result.pairing_code);
      setDeviceNotice("One-time pairing code created. It expires in five minutes.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not create a pairing code.");
    } finally {
      setDeviceBusy(false);
    }
  }

  async function revokeDevice(deviceId: string) {
    if (demoMode || role !== "admin") return;
    setDeviceBusy(true);
    setError("");
    try {
      await request(`/v1/devices/${deviceId}`, { method: "DELETE" });
      await refreshDevices();
      setDeviceNotice("Device credential revoked.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not revoke device.");
    } finally {
      setDeviceBusy(false);
    }
  }

  async function pairThisPhone() {
    setMobileBusy(true);
    setError("");
    setMobileNotice("");
    try {
      const device = await pairNativeDevice(API, mobilePairCode.trim(), `VOICEBRIDGE ${Capacitor.getPlatform()}`, Capacitor.getPlatform());
      setMobilePaired(true);
      setMobilePairCode("");
      setMobileNotice(`This phone is paired as ${device.name}. Its credential is stored in native secure storage.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Phone pairing failed.");
    } finally {
      setMobileBusy(false);
    }
  }

  async function sendPhoneHeartbeat() {
    setMobileBusy(true);
    setError("");
    setMobileNotice("");
    try {
      await sendNativeDeviceHeartbeat(API);
      setMobileNotice("Phone status heartbeat accepted by the VOICEBRIDGE API.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Phone heartbeat failed.");
    } finally {
      setMobileBusy(false);
    }
  }

  async function completeTask(taskId: string) {
    setBusy(true); setError("");
    if (demoMode) {
      setTasks(current => current.map(task => task.task_id === taskId ? { ...task, status: "completed" } : task));
      setBusy(false); setNotice("Demo task marked complete in this browser session.");
      return;
    }
    try {
      await request(`/v1/tasks/${taskId}/complete`, { method: "POST" });
      await refreshTasks();
      setNotice("Task status updated. Completion is recorded as a user attestation.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update task.");
    } finally { setBusy(false); }
  }

  async function changeTaskStatus(taskId: string, status: Task["status"]) {
    setBusy(true); setError(""); setNotice("");
    if (demoMode) {
      setTasks(current => current.map(task => task.task_id === taskId ? { ...task, status } : task));
      setBusy(false);
      setNotice(`Demo task status changed to ${status.replace("_", " ")}.`);
      return;
    }
    try {
      await request(`/v1/tasks/${taskId}/status`, {
        method: "PUT",
        body: JSON.stringify({ status })
      });
      await refreshTasks();
      setNotice(`Task moved to ${status.replace("_", " ")}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not change task status.");
    } finally {
      setBusy(false);
    }
  }

  async function startNativeVoiceCapture() {
    setListening(true);
    setVoiceStatus("Checking microphone and speech-recognition permissions…");
    try {
      const availability = await SpeechRecognition.available();
      if (!availability.available) {
        setVoiceStatus("Native speech recognition is unavailable on this device. You can type the instruction instead.");
        return;
      }
      let permission = await SpeechRecognition.checkPermissions();
      if (permission.speechRecognition !== "granted") {
        permission = await SpeechRecognition.requestPermissions();
      }
      if (permission.speechRecognition !== "granted") {
        setVoiceStatus("Microphone or speech-recognition permission was not granted.");
        return;
      }
      setVoiceStatus("Microphone active for one instruction. Speak now.");
      const result = await SpeechRecognition.start({
        language: voiceLanguage,
        maxResults: 1,
        partialResults: false,
        popup: false
      });
      const transcript = result.matches?.[0]?.trim();
      if (transcript) {
        setInstruction(current => [current, transcript].filter(Boolean).join(" "));
        setVoiceStatus("Transcript added to the draft. Review it before approval.");
      } else {
        setVoiceStatus("No speech was transcribed. You can try again or type the instruction.");
      }
    } catch {
      setVoiceStatus("Native speech recognition failed or was unavailable for this language. You can type the instruction instead.");
    } finally {
      setListening(false);
    }
  }

  function toggleVoiceCapture() {
    if (listening) {
      if (Capacitor.isNativePlatform()) {
        void SpeechRecognition.stop().catch(() => undefined);
      } else {
        voiceRecognizer.current?.stop();
      }
      setListening(false);
      setVoiceStatus("Voice capture stopped.");
      return;
    }

    if (Capacitor.isNativePlatform()) {
      void startNativeVoiceCapture();
      return;
    }

    const browserWindow = window as Window & {
      SpeechRecognition?: VoiceRecognitionConstructor;
      webkitSpeechRecognition?: VoiceRecognitionConstructor;
    };
    const Recognition = browserWindow.SpeechRecognition || browserWindow.webkitSpeechRecognition;
    if (!Recognition) {
      setVoiceStatus("Voice input is not supported in this browser. Type the instruction instead.");
      return;
    }

    const recognition = new Recognition();
    recognition.lang = voiceLanguage;
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onresult = event => {
      const transcript = event.results[0]?.[0]?.transcript?.trim();
      if (transcript) {
        setInstruction(current => [current, transcript].filter(Boolean).join(" "));
        setVoiceStatus("Transcript added to the draft. Review it before approval.");
      }
    };
    recognition.onerror = event => {
      setVoiceStatus("Voice input failed: " + event.error + ". You can type the instruction instead.");
      setListening(false);
    };
    recognition.onend = () => {
      setListening(false);
      voiceRecognizer.current = null;
    };
    voiceRecognizer.current = recognition;
    setListening(true);
    setVoiceStatus("Microphone active for one instruction. Speak now.");
    try {
      recognition.start();
    } catch {
      setListening(false);
      voiceRecognizer.current = null;
      setVoiceStatus("Could not start microphone capture. Check browser permission and try again.");
    }
  }

  useEffect(() => () => {
    voiceRecognizer.current?.stop();
    if (Capacitor.isNativePlatform()) {
      void SpeechRecognition.stop().catch(() => undefined);
    }
  }, []);
  if (!demoMode && !oidcConfigured) {
    return <main className="shell auth-shell"><section className="panel auth-panel">
      <p className="eyebrow">SECURE ACCESS REQUIRED</p>
      <h1>VOICEBRIDGE</h1>
      <p>Production sign-in is not configured. The application will not use spoofable development identity headers.</p>
      <p>Real school sign-in requires an OIDC identity provider, a public dashboard client ID, the API issuer/audience/JWKS configuration, and the exact registered callback URL. Never put a client secret in this desktop/browser application.</p>
      <div className="auth-setup">
        <strong>Deployment configuration still required</strong>
        <code>VITE_OIDC_AUTHORITY</code>
        <code>VITE_OIDC_CLIENT_ID</code>
        <code>VITE_API_URL</code>
        <p>For the API, configure <code>VOICEBRIDGE_AUTH_MODE=oidc</code>, issuer, audience, JWKS URL, tenant ID, HTTPS and the dashboard CORS allowlist.</p>
      </div>
      <button onClick={() => { setDemoMode(true); setTasks(DEMO_TASKS); setError(""); setNotice("Safe demo opened. Changes are temporary and stay in this app session; no school account, API, or device is connected."); }}>Open safe demo <b>→</b></button>
      <p className="auth-error">Safe demo uses sample data only. It does not authenticate users, contact the API, send notifications, or control devices.</p>
    </section></main>;
  }
  if (!demoMode && !authReady) {
    return <main className="shell auth-shell"><section className="panel auth-panel"><p className="eyebrow">VOICEBRIDGE</p><h2>Checking secure sign-in…</h2></section></main>;
  }
  if (!demoMode && !oidcUser) {
    return <main className="shell auth-shell"><section className="panel auth-panel"><p className="eyebrow">SCHOOL OPERATIONS</p><h1>VOICEBRIDGE</h1><p>Sign in with your school identity provider. Access is controlled by your assigned role.</p><button onClick={() => void authManager?.signinRedirect()}>Sign in securely <b>→</b></button>{error && <p className="auth-error">{error}</p>}</section></main>;
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div className="brand"><span className="brand-mark">V</span><div><strong>VOICEBRIDGE</strong><small>CONTROL CENTER</small></div></div>
        <div className="connection"><i /> {demoMode ? "Safe sample demo" : "Authenticated"} {demoMode && <button className="signout" onClick={() => { setDemoMode(false); setTasks([]); setPreview(null); setNotice(""); }}>Exit demo</button>} {!demoMode && <button className="signout" onClick={() => void authManager?.signoutRedirect()}>Sign out</button>}</div>
      </header>

      {demoMode && <div className="demo-banner">PUBLIC DEMO · Sample data stays in this browser session. No real school accounts, notifications, or device actions are connected.</div>}

      <section className="hero">
        <div>
          <p className="eyebrow">SCHOOL OPERATIONS · EARLY ACCESS</p>
          <h1>Clear instructions.<br /><span>Work that moves.</span></h1>
          <p className="subhead">Turn spoken or written instructions into reviewed tasks, with ownership and progress visible to the right people.</p>
        </div>
        <div className="hero-stat"><span>01</span><small>WORKFLOW ENGINE<br />ACTIVE PROTOTYPE</small></div>
      </section>

      {demoMode && <section className="identity panel">
        <div><label htmlFor="actor">DEVELOPMENT IDENTITY</label><input id="actor" value={actorId} onChange={e => setActorId(e.target.value)} /></div>
        <div><label htmlFor="role">ROLE</label><select id="role" value={role} onChange={e => { setRole(e.target.value as Role); setActorId(e.target.value === "teacher" ? "teacher-demo" : "principal-demo"); }}><option value="principal">Principal</option><option value="teacher">Teacher</option><option value="admin">Admin</option></select></div>
        <p>Demo headers only — not production authentication.</p>
      </section>}

      {!demoMode && Capacitor.isNativePlatform() && <section className="panel device-panel">
        <div className="section-heading"><div><p className="eyebrow">THIS PHONE</p><h2>Secure device pairing</h2></div><span className="step">{mobilePaired ? "PAIRED" : "NOT PAIRED"}</span></div>
        {!mobilePaired && <><p className="device-help">Enter the one-time code generated by a school administrator. The code expires after five minutes and can only be used once.</p><input aria-label="One-time pairing code" value={mobilePairCode} onChange={e => setMobilePairCode(e.target.value)} placeholder="Paste one-time pairing code" /><button disabled={mobileBusy || mobilePairCode.trim().length < 20} onClick={pairThisPhone}>Pair this phone</button></>}
        {mobilePaired && <button disabled={mobileBusy} onClick={sendPhoneHeartbeat}>Send status heartbeat</button>}
        {mobileNotice && <p className="device-help">{mobileNotice}</p>}
        <p className="device-help">The app sends status only when you tap the heartbeat button. It does not run continuous tracking or remote commands.</p>
      </section>}

      {role !== "teacher" && <section className="panel composer">
        <div className="section-heading"><div><p className="eyebrow">INSTRUCTION COMPOSER</p><h2>What needs to happen?</h2></div><span className="step">01 / DRAFT</span></div>
        <div className="voice-row">
          <select aria-label="Voice language" value={voiceLanguage} onChange={e => setVoiceLanguage(e.target.value)}>
            <option value="en-IN">English (India)</option>
            <option value="te-IN">Telugu</option>
            <option value="hi-IN">Hindi</option>
          </select>
          <button type="button" className={`voice-button ${listening ? "listening" : ""}`} onClick={toggleVoiceCapture}>
            {listening ? "Stop microphone" : "Speak instruction"} <b>{listening ? "■" : "●"}</b>
          </button>
          <span>One-time mic capture. Device/browser speech services may process audio; avoid student-sensitive details.</span>
        </div>
        {voiceStatus && <p className="voice-status" aria-live="polite">{voiceStatus}</p>}
        <textarea value={instruction} onChange={e => setInstruction(e.target.value)} placeholder="Example: Prepare the science timetable and share it with all teachers by Friday." rows={4} />
        <div className="composer-footer"><span>Nothing is sent or executed at this stage.</span><button disabled={busy || instruction.trim().length < 3} onClick={createPreview}>{busy ? "Working…" : "Create review draft"} <b>→</b></button></div>
      </section>}

      {preview && <section className="panel review">
        <div className="section-heading"><div><p className="eyebrow">REVIEW REQUIRED</p><h2>Confirm the details</h2></div><span className="step">02 / APPROVAL</span></div>
        <div className="original"><small>ORIGINAL INSTRUCTION</small><p>{preview.original_text}</p></div>
        <div className="proposed"><small>PROPOSED TASK</small>{preview.tasks.map(task => <article key={task.task_id}><strong>{task.title}</strong><p>{task.description}</p>{task.requires_external_action && <span className="tag">External action — approval required</span>}</article>)}</div>
        <div className="fields">
          <div><label htmlFor="assignee">ASSIGN TO (TEACHER ID)</label><input id="assignee" value={assignee} onChange={e => setAssignee(e.target.value)} placeholder="e.g. teacher-demo" /></div>
          <div><label htmlFor="deadline">DEADLINE</label><input id="deadline" value={deadline} onChange={e => setDeadline(e.target.value)} placeholder="e.g. 2026-12-18" /></div>
        </div>
        <div className="clarifications"><small>CLARIFICATIONS — ANSWER EACH ITEM</small>{preview.clarification_needed.map(item => <label key={item}>{item}<input value={answers[item] || ""} onChange={e => setAnswers(current => ({ ...current, [item]: e.target.value }))} placeholder="Enter explicit confirmation" /></label>)}</div>
        <div className="composer-footer"><button className="secondary" onClick={() => setPreview(null)}>Discard draft</button><button disabled={busy || Object.values(answers).some(value => !value.trim())} onClick={approvePreview}>{busy ? "Approving…" : "Approve and create tasks"} <b>→</b></button></div>
      </section>}

      <section className="panel task-panel">
        <div className="section-heading"><div><p className="eyebrow">LIVE WORK QUEUE</p><h2>{role === "teacher" ? "Your assigned work" : "School tasks"}</h2></div><button className="refresh" onClick={refreshTasks}>↻ Refresh</button></div>
        {(demoMode && role === "teacher" ? tasks.filter(task => task.assignee === actorId) : tasks).length === 0 ? <div className="empty"><span>✓</span><strong>No tasks yet</strong><p>Approved instructions will appear here.</p></div> : <div className="task-list">{(demoMode && role === "teacher" ? tasks.filter(task => task.assignee === actorId) : tasks).map(task => <article className="task" key={task.task_id}><div className="task-icon">✓</div><div className="task-copy"><strong>{task.title}</strong><p>{task.description}</p><small>{task.assignee ? `Assigned: ${task.assignee}` : "Unassigned"}{task.due_date_text ? ` · Due: ${task.due_date_text}` : ""}</small></div><span className={`status ${task.status}`}>{task.status.replace("_", " ")}</span>{task.status !== "completed" && <div className="task-actions">{task.status === "pending" && <button className="secondary" disabled={busy} onClick={() => void changeTaskStatus(task.task_id, "in_progress")}>Start</button>}{task.status === "blocked" && <button className="secondary" disabled={busy} onClick={() => void changeTaskStatus(task.task_id, "in_progress")}>Resume</button>}{task.status !== "blocked" && <button className="secondary" disabled={busy} onClick={() => void changeTaskStatus(task.task_id, "blocked")}>Block</button>}<button className="complete" disabled={busy} onClick={() => completeTask(task.task_id)}>Complete</button></div>}</article>)}</div>}
      </section>

      {!demoMode && role !== "teacher" && <section className="panel audit-panel">
        <div className="section-heading">
          <div><p className="eyebrow">ACCOUNTABILITY</p><h2>Recent audit activity</h2></div>
          <button className="refresh" disabled={auditBusy} onClick={refreshAudit}>↻ Refresh</button>
        </div>
        {auditEvents.length === 0
          ? <div className="empty"><span>✓</span><strong>No recorded activity yet</strong><p>Approved instructions, task changes and device actions will appear here.</p></div>
          : <div className="audit-list">{auditEvents.map(event => <article className="audit-event" key={event.event_id}>
              <div><strong>{event.action.replaceAll(".", " ")}</strong><p>{event.actor_id} · {event.actor_role} · {event.resource_id}</p></div>
              <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString()}</time>
            </article>)}</div>}
      </section>}

      {!demoMode && <section className="panel notification-panel">
        <div className="section-heading">
          <div><p className="eyebrow">PERSONAL INBOX</p><h2>Notifications</h2></div>
          <button className="refresh" disabled={notificationBusy} onClick={refreshNotifications}>↻ Refresh</button>
        </div>
        {notificationPreferences && <label className="notification-preference">
          <input
            type="checkbox"
            checked={notificationPreferences.task_assigned_in_app}
            disabled={notificationBusy}
            onChange={event => void updateTaskNotificationPreference(event.target.checked)}
          />
          <span><strong>Task assignment alerts</strong><small>Show an in-app notification when work is assigned to you.</small></span>
        </label>}
        <div className="channel-consent">
          <div className="channel-consent-heading">
            <strong>External notification consent</strong>
            <small>Each channel is optional and controlled separately. Consent is for task-assignment alerts only.</small>
          </div>
          <div className="channel-consent-grid">
            {(["email", "sms", "whatsapp", "push"] as DeliveryChannel[]).map(channel => {
              const consent = channelConsents.find(item => item.channel === channel);
              return <label className="channel-consent-option" key={channel}>
                <input
                  type="checkbox"
                  checked={Boolean(consent?.enabled)}
                  disabled={notificationBusy}
                  onChange={event => void updateChannelConsent(channel, event.target.checked)}
                />
                <span><strong>{channel.toUpperCase()}</strong><small>{consent?.enabled ? "Consent enabled" : "Off — no permission recorded"}</small></span>
              </label>;
            })}
          </div>
          <p className="device-help">These controls record or withdraw consent only. No external provider is connected and no messages are sent.</p>
        </div>
        {notifications.length === 0 ? <div className="empty"><span>✉</span><strong>No notifications</strong><p>Assigned work will appear here after an instruction is approved.</p></div> :
          <div className="notification-list">{notifications.map(item => <article className={`notification ${item.read_at ? "read" : "unread"}`} key={item.notification_id}>
            <div className="notification-copy"><strong>{item.title}</strong><p>{item.message}</p><small>{new Date(item.created_at).toLocaleString()} · {item.delivery_status === "in_app_available" ? "Available in this inbox" : item.delivery_status}</small></div>
            {item.read_at ? <span className="read-label">Read</span> : <button className="secondary" disabled={notificationBusy} onClick={() => void markNotificationRead(item.notification_id)}>Mark read</button>}
          </article>)}</div>}
        <div className="delivery-monitor">
          <div className="delivery-monitor-heading"><strong>Delivery operations</strong><small>{deliveryMetrics?.scope === "recipient" ? "Your delivery queue" : "School-wide delivery queue"} · refreshed with inbox</small></div>
          {deliveryMetrics ? <>
            <div className="delivery-metrics-grid">
              {(["queued", "sending", "retrying", "delivered", "failed", "cancelled"] as const).map(state => <div className="delivery-metric" key={state}><span>{state.replace("_", " ")}</span><strong>{deliveryMetrics.counts[state]}</strong></div>)}
            </div>
            <p className="device-help">{deliveryMetrics.due_now} item(s) currently due · Provider connected: no · Last queue update: {deliveryMetrics.last_updated_at ? new Date(deliveryMetrics.last_updated_at).toLocaleString() : "no activity"}</p>
            <p className="device-help">“Delivered” means the adapter reported success; it does not prove that a person received or read a message. External dispatch remains disabled until a provider is configured.</p>
          </> : <p className="device-help">Delivery metrics are not available yet.</p>}
        </div>
        <p className="device-help">These are in-app notifications only. No email, SMS, WhatsApp, or push message is sent.</p>
      </section>}

      {role !== "teacher" && <section className="panel device-panel">
        <div className="section-heading">
          <div><p className="eyebrow">DEVICE GATEWAY</p><h2>Paired devices</h2></div>
          <div className="device-actions">
            <button className="secondary" disabled={demoMode || deviceBusy} onClick={refreshDevices}>Refresh</button>
            <button disabled={demoMode || deviceBusy} onClick={issueDevicePairingCode}>Generate pairing code</button>
          </div>
        </div>
        {demoMode ? <p className="device-help">The public demo does not connect to real devices. Pairing is available only through a locally configured API or an OIDC-protected HTTPS deployment.</p> : <>
          {pairingCode && <div className="pairing-code"><small>ONE-TIME PAIRING CODE · EXPIRES IN 5 MINUTES</small><strong>{pairingCode}</strong><p>Claim this code from the device you are pairing. It can be used once.</p></div>}
          {deviceNotice && <p className="device-help">{deviceNotice}</p>}
          {devices.length === 0 ? <div className="empty"><span>⌁</span><strong>No paired devices loaded</strong><p>Generate a pairing code, then refresh after a device claims it.</p></div> : <div className="device-list">{devices.map(device => <article className="device" key={device.device_id}>
            <div className="device-symbol">▣</div>
            <div className="device-copy"><strong>{device.name}</strong><p>{device.platform} · {device.capabilities.join(", ") || "No capabilities"}</p><small>{device.last_seen_at ? `Last seen: ${new Date(device.last_seen_at).toLocaleString()}` : "Waiting for first heartbeat"}</small><small className="printer-status">Connection freshness: {device.connection_status === "fresh" ? "recent" : device.connection_status === "stale" ? "stale — check device connection" : "no heartbeat yet"}</small>{device.battery_status && <small className="printer-status">Battery: {device.battery_status.level_percent}% · {device.battery_status.is_charging ? "charging" : "not charging"}</small>}{device.printer_status?.length > 0 && <small className="printer-status">{device.printer_status.map(printer => `${printer.printer_name}: ${printer.status} · ${printer.jobs_waiting} queued`).join(" | ")}</small>}</div>
            <span className={`status ${device.revoked_at ? "blocked" : device.state}`}>{device.revoked_at ? "revoked" : device.state}</span>
            {role === "admin" && !device.revoked_at && <button className="secondary" disabled={deviceBusy} onClick={() => revokeDevice(device.device_id)}>Revoke</button>}
          </article>)}</div>}
        </>}
      </section>}

      {error && <div className="toast error">{error}</div>}
      {notice && <div className="toast success">{notice}</div>}
      <footer><span>VOICEBRIDGE · BUILD 0.1.0</span><span>Permission-first by design</span></footer>
    </main>
  );
}