import { execFile, spawn } from "node:child_process";
import { promisify } from "node:util";
import path from "node:path";
import { requestWorkspace } from "../../lib/account-workspace";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const execute = promisify(execFile);
const root = path.resolve(process.cwd(), "..");
const python = path.join(root, ".venv", "bin", "python");
function supportsDesktopPrefill(request, scope) {
  return scope.local || (Boolean(process.env.JOBBOT_PYTHON_API) &&
    /^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?$/i.test(request.headers.get("host") || ""));
}

// Chromium does not fit in a 512 MB Render instance. After upgrading the plan, set JOBBOT_BROWSER=1.
const browserAvailable = (process.env.JOBBOT_BROWSER ?? (process.env.RENDER === "true" ? "0" : "1")) === "1";

function start(scope, kind, args, options = {}) {
  const {state, workers, env} = scope;
  const operation = { running: true, lines: [], exitCode: null, ...options };
  state[kind] = operation;
  function append(message) {
    operation.lines.push(...message.trim().split("\n").filter(Boolean));
    operation.lines = operation.lines.slice(-30);
  }
  const child = spawn(python, ["-u", ...args], { cwd: root, env, stdio: ["ignore", "pipe", "pipe"] });
  workers.set(kind, child);
  child.stdout.on("data", (chunk) => append(chunk.toString()));
  child.stderr.on("data", (chunk) => append(chunk.toString()));
  child.on("error", (error) => {
    append(error.message);
    operation.running = false;
    operation.exitCode = 1;
  });
  child.on("close", (code) => {
    if (workers.get(kind) === child) workers.delete(kind);
    operation.running = false;
    operation.stopping = false;
    operation.exitCode ??= code ?? 1;
  });
  return operation;
}

export async function GET(request) {
  let scope;
  try {
    scope = await requestWorkspace(request);
  } catch (error) {
    console.error("Workspace restore failed", { code: error.code, signal: error.signal });
    return Response.json({ error: "Your saved workspace is temporarily unavailable. Try again in a moment." }, { status: 503 });
  }
  if (!scope) return Response.json({ error: "Sign in to open your workspace." }, { status: 401 });
  const {state, env} = scope;
  if (new URL(request.url).searchParams.get("download") === "applications") {
    try {
      const { stdout } = await execute(python, ["-m", "jobbot.dashboard", "csv"],
        { cwd: root, env, timeout: 15000, maxBuffer: 16 * 1024 * 1024 });
      return new Response(stdout, { headers: {
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": 'attachment; filename="applications.csv"',
        "Cache-Control": "no-store",
      }});
    } catch {
      return Response.json({ error: "Could not export applications." }, { status: 500 });
    }
  }
  try {
    if (scope.local && process.env.JOBBOT_PYTHON_API) {
      try {
        const response = await fetch(`${process.env.JOBBOT_PYTHON_API}/snapshot`,
          { cache: "no-store", signal: AbortSignal.timeout(4000) });
        if (response.ok) {
          const snapshot = await response.json();
          if (snapshot.application && Array.isArray(snapshot.hands_off_boards) && snapshot.jobs.every(job => "auto_submit_available" in job)) {
            return Response.json({ ...snapshot, operations: state, desktop_prefill: true });
          }
        }
      } catch {
        // Fall back to launching Python directly if the local API is unavailable.
      }
    }
    scope.snapshotRequest ??= execute(python, ["-m", "jobbot.dashboard"], {
      cwd: root, env, timeout: 25000, maxBuffer: 8 * 1024 * 1024,
    }).then(({ stdout }) => JSON.parse(stdout)).finally(() => { delete scope.snapshotRequest; });
    const snapshot = await scope.snapshotRequest;
    scope.lastSnapshot = snapshot;
    return Response.json({ ...snapshot, operations: state, desktop_prefill: supportsDesktopPrefill(request, scope) });
  } catch (error) {
    const pythonError = error.stderr?.trim().split("\n").at(-1)?.match(/^[\w.]+(?:Error|Exception):/)?.[0];
    console.error("Workspace snapshot failed", { code: error.code, signal: error.signal, pythonError });
    if (scope.lastSnapshot) {
      // A transient failure (timeout or a killed child under memory pressure) should not hide running automation.
      return Response.json({ ...scope.lastSnapshot, operations: state, stale: true,
        desktop_prefill: supportsDesktopPrefill(request, scope) });
    }
    return Response.json({ error: "Could not load the Python workspace." }, { status: 500 });
  }
}

export async function POST(request) {
  let scope;
  try {
    scope = await requestWorkspace(request);
  } catch (error) {
    console.error("Workspace restore failed", { code: error.code, signal: error.signal });
    return Response.json({ error: "Your saved workspace is temporarily unavailable. Try again in a moment." }, { status: 503 });
  }
  if (!scope) return Response.json({ error: "Sign in to open your workspace." }, { status: 401 });
  const {state, workers, env} = scope;
  const host = request.headers.get("host");
  if (!["http://" + host, "https://" + host].includes(request.headers.get("origin")) ||
      !request.headers.get("content-type")?.startsWith("application/json") ||
      Number(request.headers.get("content-length")) > 16000) {
    return Response.json({ error: "Request origin is invalid." }, { status: 403 });
  }
  if (scope.uploading) return Response.json({ error: "Wait for the resume upload to finish." }, { status: 409 });
  try {
    const { action, jobId, jobIds, status, settings, company, title, approved, postings, boards, resumeSha256, contactSignature, details } = await request.json();
    if ((!scope.local && ["batch", "add-company"].includes(action)) ||
        (action === "apply" && !supportsDesktopPrefill(request, scope))) {
      return Response.json({ error: "Use the employer's posting link for manual applications." }, { status: 400 });
    }
    if (action === "application-details") {
      if (approved !== true || !details || typeof details !== "object" || JSON.stringify(details).length > 8000) {
        return Response.json({ error: "Review and confirm the application details before saving." }, { status: 400 });
      }
      try {
        const output = await new Promise((resolve, reject) => {
          const child = execFile(python, ["-m", "jobbot.dashboard", "application-details"], { cwd: root, env, timeout: 25000 },
            (error, stdout) => error ? reject(error) : resolve(stdout));
          child.stdin.on("error", reject);
          child.stdin.end(JSON.stringify(details));
        });
        const result = JSON.parse(output);
        if (result.error) return Response.json({ error: result.error }, { status: result.status });
        return Response.json(result);
      } catch (error) {
        console.error("Application details save failed", { code: error.code, signal: error.signal });
        return Response.json({ error: "Could not save application details. Try again in a moment." }, { status: 503 });
      }
    }
    if (["start-hands-off", "approved-auto-batch", "approved-auto-submit", "batch", "apply"].includes(action) && !browserAvailable) {
      return Response.json({ error: "Online auto-apply needs a Render plan with at least 2 GB of memory. Apply with the employer link, or run the app on your computer to let the agent apply." }, { status: 503 });
    }
    if (["start-hands-off", "approved-auto-batch", "approved-auto-submit", "batch", "apply"].includes(action)) {
      try {
        await execute(python, ["-m", "jobbot.dashboard", "require-application-details"], { cwd: root, env, timeout: 10000 });
      } catch {
        return Response.json({ error: "Confirm your application email, name, and phone before applying." }, { status: 409 });
      }
    }
    if (action === "settings") {
      const valid = settings && typeof settings === "object" && !Array.isArray(settings)
        && JSON.stringify(settings).length <= 8000;
      if (!valid) return Response.json({ error: "Invalid settings." }, { status: 400 });
      await new Promise((resolve, reject) => {
        const child = execFile(python, ["-m", "jobbot.dashboard", "settings"], { cwd: root, env, timeout: 25000 },
          error => error ? reject(error) : resolve());
        child.stdin.on("error", reject);
        child.stdin.end(JSON.stringify(settings));
      });
      return Response.json({ ok: true });
    }
    if (action === "add-company") {
      if (typeof company !== "string" || !company.trim() || company.length > 100) {
        return Response.json({ error: "Enter a company name." }, { status: 400 });
      }
      const { stdout } = await execute(python, ["-m", "jobbot.dashboard", "add-company", company],
        { cwd: root, env, timeout: 25000 });
      return Response.json({ message: stdout.trim() });
    }
    if (["approved-auto-batch", "approved-auto-submit", "batch"].includes(action) &&
        state.automation?.running && state.automation?.mode === "hands-off") {
      return Response.json({ error: "Stop hands-off automation before starting a separate browser application." }, { status: 409 });
    }
    if (action === "start-hands-off") {
      if (state.automation?.running || state.search?.running || state.application?.running) {
        return Response.json({ error: "Stop the current scan or application session first." }, { status: 409 });
      }
      if (approved !== true || typeof resumeSha256 !== "string" || !/^[a-f0-9]{64}$/.test(resumeSha256) ||
          typeof contactSignature !== "string" || !/^[a-f0-9]{64}$/.test(contactSignature) ||
          !Array.isArray(boards) || !boards.length || boards.length > 10 ||
          !boards.every(board => board && typeof board.key === "string" && /^(?:gh|lv|as):[A-Za-z0-9_.-]{1,120}$/.test(board.key)
            && typeof board.company === "string" && board.company.length > 0 && board.company.length <= 200) ||
          new Set(boards.map(board => board.key)).size !== boards.length) {
        return Response.json({ error: "Choose and approve the exact employer boards first." }, { status: 400 });
      }
      const approval = JSON.stringify({ resumeSha256, contactSignature, boards: boards.map(({key, company}) => ({key, company})) });
      return Response.json({ operation: start(scope, "automation", ["run.py", "continuous-approved", approval],
        { mode: "hands-off", employers: boards.map(board => board.company) }) }, { status: 202 });
    }
    if (action === "approved-auto-batch" || action === "approved-auto-submit") {
      const selected = action === "approved-auto-submit" ? [{ jobId, company, title }] : postings;
      if (approved !== true || !Array.isArray(selected) || !selected.length || selected.length > 10 ||
          !selected.every(item => item && typeof item.jobId === "string" && /^[a-zA-Z0-9_.:-]{1,180}$/.test(item.jobId)
            && typeof item.company === "string" && item.company.length > 0 && item.company.length <= 200
            && typeof item.title === "string" && item.title.length > 0 && item.title.length <= 400)
          || new Set(selected.map(item => item.jobId)).size !== selected.length) {
        return Response.json({ error: "Approve the named recipients and postings before submitting." }, { status: 400 });
      }
      if (state.application?.running) return Response.json({ error: "An application is already running." }, { status: 409 });
      const approval = JSON.stringify({
        postings: selected.map(({ jobId, company, title }) => ({ jobId, company, title })),
        requirePrepared: Boolean(state.automation?.running),
      });
      return Response.json({ operation: start(scope, "application", ["run.py", "approved-auto-submit", approval]) }, { status: 202 });
    }
    if (action === "batch") {
      if (!Array.isArray(jobIds) || !jobIds.length || jobIds.length > 10 ||
          !jobIds.every(id => typeof id === "string" && /^[a-zA-Z0-9_.:-]{1,180}$/.test(id))) {
        return Response.json({ error: "Select up to 10 valid openings." }, { status: 400 });
      }
      if (state.application?.running) return Response.json({ error: "Close the current application tab first." }, { status: 409 });
      return Response.json({ operation: start(scope, "application", ["run.py", "batch", ...jobIds]) }, { status: 202 });
    }
    if (action === "start-automation") {
      if (state.automation?.running || state.search?.running || state.application?.running) {
        return Response.json({ error: "A scan or application session is already running." }, { status: 409 });
      }
      return Response.json({ operation: start(scope, "automation", ["run.py", "continuous", "--supervised"]) }, { status: 202 });
    }
    if (action === "stop-automation") {
      const worker = workers.get("automation");
      if (!worker || !state.automation?.running) {
        return Response.json({ error: "Automation is already stopped." }, { status: 409 });
      }
      state.automation.stopping = true;
      worker.kill("SIGTERM");
      return Response.json({ operation: state.automation }, { status: 202 });
    }
    if (action === "search" || action === "catalog-matches") {
      if (action === "catalog-matches" && (scope.local || state.application?.running)) {
        return Response.json({ error: "Cached matches require an account workspace with no active application session." }, { status: 409 });
      }
      if (state.automation?.running) return Response.json({ error: "Automation is already scanning career pages." }, { status: 409 });
      if (state.search?.running) return Response.json({ error: "A search is already running." }, { status: 409 });
      return Response.json({ operation: start(scope, "search", ["run.py", action]) }, { status: 202 });
    }
    if (typeof jobId !== "string" || !/^[a-zA-Z0-9_.:-]{1,180}$/.test(jobId)) {
      return Response.json({ error: "Invalid job ID." }, { status: 400 });
    }
    if (action === "apply") {
      if (state.application?.running) return Response.json({ error: "Close the current application tab first." }, { status: 409 });
      const automation = state.automation;
      if (automation?.running && automation.mode === "hands-off") {
        const worker = workers.get("automation");
        if (!worker) {
          return Response.json({ error: "The automation worker is unavailable. Reload the workspace before opening a review." }, { status: 409 });
        }
        const queued = { running: true, lines: ["Waiting for hands-off automation to stop before opening the review window."], exitCode: null };
        state.application = queued;
        worker.once("close", () => start(scope, "application", ["run.py", "apply", jobId]));
        if (!automation.stopping) {
          automation.stopping = true;
          worker.kill("SIGTERM");
        }
        return Response.json({ operation: queued }, { status: 202 });
      }
      return Response.json({ operation: start(scope, "application", ["run.py", "apply", jobId]) }, { status: 202 });
    }
    if (action === "status" && ["applied", "interview", "offer", "rejected", "skipped", "new"].includes(status)) {
      await execute(python, ["-m", "jobbot.dashboard", jobId, status], { cwd: root, env, timeout: 25000 });
      return Response.json({ ok: true });
    }
    return Response.json({ error: "Unknown action." }, { status: 400 });
  } catch {
    return Response.json({ error: "The requested operation could not be completed." }, { status: 500 });
  }
}
