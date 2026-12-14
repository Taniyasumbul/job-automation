import { execFile } from "node:child_process";
import path from "node:path";
import { cookies } from "next/headers";

export const visitorCookie = "jobbot_visitor";
const root = path.resolve(process.cwd(), "..");
const python = path.join(root, ".venv", "bin", "python");

export function accountCommand(action, fields) {
  return new Promise((resolve, reject) => {
    const worker = execFile(python, ["-m", "jobbot.accounts", action],
      { cwd: root, timeout: 15000, maxBuffer: 256 * 1024 }, (error, stdout) => {
        if (error) return reject(error);
        try { resolve(JSON.parse(stdout)); } catch (parseError) { reject(parseError); }
      });
    worker.stdin.on("error", reject);
    worker.stdin.end(JSON.stringify(fields));
  });
}

export async function currentVisitor() {
  const token = (await cookies()).get(visitorCookie)?.value;
  if (!token) return null;
  try {
    const result = await accountCommand("session", { token });
    return result.authenticated === true ? { email: result.email, profile: result.profile } : null;
  } catch {
    return null;
  }
}

export async function visitorSession() {
  return Boolean(await currentVisitor());
}

export async function saveVisitorProfile(profile) {
  const token = (await cookies()).get(visitorCookie)?.value;
  if (!token) return false;
  try {
    const { candidateName, graduation, skills, roles, locations, resumeFile, jobs, related, count, relatedCount, catalogSize, catalogLocationCount } = profile;
    return (await accountCommand("save-profile", {
      token, profile: { candidateName, graduation, skills, roles, locations, resumeFile, jobs, related, count, relatedCount, catalogSize, catalogLocationCount },
    })).saved === true;
  } catch {
    return false;
  }
}
