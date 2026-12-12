import { useEffect, useMemo, useState } from "react";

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

const API = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

export default function App() {
  const [role, setRole] = useState<Role>("principal");
  const [actorId, setActorId] = useState("principal-demo");
  const [instruction, setInstruction] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [assignee, setAssignee] = useState("");
  const [deadline, setDeadline] = useState("");
  const [tasks, setTasks] = useState<Task[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const headers = useMemo(() => ({
    "Content-Type": "application/json",
    "X-Actor-Id": actorId,
    "X-Actor-Role": role
  }), [actorId, role]);

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await fetch(API + path, {
      ...init,
      headers: { ...headers, ...(init.headers || {}) }
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body as T;
  }

  async function refreshTasks() {
    try {
      const result = await request<{ tasks: Task[] }>("/v1/tasks");
      setTasks(result.tasks);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load tasks.");
    }
  }

  useEffect(() => { void refreshTasks(); }, [role, actorId]);

  async function createPreview() {
    setBusy(true); setError(""); setNotice(""); setPreview(null);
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

  async function completeTask(taskId: string) {
    setBusy(true); setError("");
    try {
      await request(`/v1/tasks/${taskId}/complete`, { method: "POST" });
      await refreshTasks();
      setNotice("Task status updated. Completion is recorded as a user attestation.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update task.");
    } finally { setBusy(false); }
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div className="brand"><span className="brand-mark">V</span><div><strong>VOICEBRIDGE</strong><small>CONTROL CENTER</small></div></div>
        <div className="connection"><i /> Local API</div>
      </header>

      <section className="hero">
        <div>
          <p className="eyebrow">SCHOOL OPERATIONS · EARLY ACCESS</p>
          <h1>Clear instructions.<br /><span>Work that moves.</span></h1>
          <p className="subhead">Turn spoken or written instructions into reviewed tasks, with ownership and progress visible to the right people.</p>
        </div>
        <div className="hero-stat"><span>01</span><small>WORKFLOW ENGINE<br />ACTIVE PROTOTYPE</small></div>
      </section>

      <section className="identity panel">
        <div><label htmlFor="actor">DEVELOPMENT IDENTITY</label><input id="actor" value={actorId} onChange={e => setActorId(e.target.value)} /></div>
        <div><label htmlFor="role">ROLE</label><select id="role" value={role} onChange={e => { setRole(e.target.value as Role); setActorId(e.target.value === "teacher" ? "teacher-demo" : "principal-demo"); }}><option value="principal">Principal</option><option value="teacher">Teacher</option><option value="admin">Admin</option></select></div>
        <p>Demo headers only — not production authentication.</p>
      </section>

      {role !== "teacher" && <section className="panel composer">
        <div className="section-heading"><div><p className="eyebrow">INSTRUCTION COMPOSER</p><h2>What needs to happen?</h2></div><span className="step">01 / DRAFT</span></div>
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
        {tasks.length === 0 ? <div className="empty"><span>✓</span><strong>No tasks yet</strong><p>Approved instructions will appear here.</p></div> : <div className="task-list">{tasks.map(task => <article className="task" key={task.task_id}><div className="task-icon">✓</div><div className="task-copy"><strong>{task.title}</strong><p>{task.description}</p><small>{task.assignee ? `Assigned: ${task.assignee}` : "Unassigned"}{task.due_date_text ? ` · Due: ${task.due_date_text}` : ""}</small></div><span className={`status ${task.status}`}>{task.status.replace("_", " ")}</span>{task.status !== "completed" && <button className="complete" disabled={busy} onClick={() => completeTask(task.task_id)}>Complete</button>}</article>)}</div>}
      </section>

      {error && <div className="toast error">{error}</div>}
      {notice && <div className="toast success">{notice}</div>}
      <footer><span>VOICEBRIDGE · BUILD 0.1.0</span><span>Permission-first by design</span></footer>
    </main>
  );
}