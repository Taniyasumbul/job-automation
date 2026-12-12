import { createHash } from "node:crypto";
import path from "node:path";
import { currentVisitor } from "./visitor-auth";

const root = path.resolve(process.cwd(), "..");
const workspaces = globalThis.jobbotAccountWorkspaces ??= new Map();

export function userWorkspace(account) {
  const id = createHash("sha256").update(account.email).digest("hex");
  if (!workspaces.has(id)) {
    const parent = process.env.JOBBOT_USERS_DIR || path.join(root, "data", "users");
    const env = { ...process.env, JOBBOT_WORKSPACE_DIR: path.join(parent, id) };
    delete env.JOBBOT_SETTINGS_PATH;
    workspaces.set(id, { env, state: {}, workers: new Map(), local: false, uploading: false });
  }
  return workspaces.get(id);
}

export async function requestWorkspace(request) {
  if (new URL(request.url).searchParams.get("local") === "1") {
    const loopback = /^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i.test(request.headers.get("host") || "");
    if (process.env.JOBBOT_LOCAL_WORKSPACE !== "1" || !loopback) return null;
    return globalThis.jobbotLocalWorkspace ??= {
      env: process.env, local: true,
      state: globalThis.jobDashboardState ??= {},
      workers: globalThis.jobDashboardWorkers ??= new Map(),
    };
  }
  const account = await currentVisitor();
  return account ? userWorkspace(account) : null;
}
