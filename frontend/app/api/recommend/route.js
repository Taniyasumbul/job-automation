import { execFile } from "node:child_process";
import path from "node:path";
import { saveVisitorProfile, currentVisitor } from "../../lib/visitor-auth";
import { restoreWorkspace, userWorkspace } from "../../lib/account-workspace";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const maxBytes = 5 * 1024 * 1024;
const root = path.resolve(process.cwd(), "..");
const python = path.join(root, ".venv", "bin", "python");
let active = 0;

export async function POST(request) {
  const account = await currentVisitor();
  if (!account) {
    return Response.json({ error: "Sign in before uploading a resume." }, { status: 401 });
  }
  const length = Number(request.headers.get("content-length"));
  if (!Number.isFinite(length) || length <= 0 || length > maxBytes + 65536) {
    return Response.json({ error: "Upload a PDF resume up to 5 MB." }, { status: length > maxBytes ? 413 : 400 });
  }
  if (!request.headers.get("content-type")?.startsWith("multipart/form-data")) {
    return Response.json({ error: "Choose a PDF resume to upload." }, { status: 400 });
  }
  if (active >= 3) {
    return Response.json({ error: "The resume reader is busy. Try again shortly." }, { status: 429 });
  }
  active += 1;
  let uploadScope;
  try {
    const form = await request.formData();
    const file = form.get("resume");
    const location = form.get("location");
    const role = form.get("role");
    if (!(file instanceof File) || !file.size || file.size > maxBytes || !/\.pdf$/i.test(file.name)) {
      return Response.json({ error: "Choose a PDF resume under 5 MB." }, { status: 400 });
    }
    const retain = form.get("keepForAutomation") === "yes";
    if (retain) {
      const scope = userWorkspace(account);
      if (scope.uploading || Object.values(scope.state).some(op => op?.running)) {
        return Response.json({ error: "Stop your current automation or application before replacing its resume." }, { status: 409 });
      }
      scope.uploading = true;
      delete scope.lastSnapshot;
      uploadScope = scope;
      await restoreWorkspace(scope);
    }
    const content = Buffer.from(await file.arrayBuffer());
    const output = await new Promise((resolve, reject) => {
      const child = execFile(python, ["-m", "jobbot.recommend", typeof location === "string" ? location.trim().slice(0, 90) : "", typeof role === "string" ? role.trim().slice(0, 90) : ""],
        { cwd: root, timeout: 20000, maxBuffer: 1024 * 1024 },
        (error, stdout) => error ? reject(error) : resolve(stdout));
      child.stdin.on("error", reject);
      child.stdin.end(content);
    });
    const result = JSON.parse(output);
    if (!result.error) {
      result.resumeFile = file.name.split(/[\\/]/).pop().slice(0, 120);
      if (uploadScope) {
        if ((await currentVisitor())?.email !== account.email) {
          return Response.json({ error: "Sign in again before saving your automation resume." }, { status: 401 });
        }
        await new Promise((resolve, reject) => {
          const child = execFile(python, ["-m", "jobbot.upload_resume"], { cwd: root, env: uploadScope.env, timeout: 30000 },
            error => error ? reject(error) : resolve());
          child.stdin.on("error", reject);
          child.stdin.end(content);
        });
        result.savedForAutomation = true;
      }
      result.profileSaved = await saveVisitorProfile(result);
    }
    return Response.json(result, { status: result.error ? 422 : 200, headers: { "Cache-Control": "no-store" } });
  } catch {
    return Response.json({ error: "The resume could not be analyzed. Try another PDF." }, { status: 422 });
  } finally {
    if (uploadScope) uploadScope.uploading = false;
    active -= 1;
  }
}
