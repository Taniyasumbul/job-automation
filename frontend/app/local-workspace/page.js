import { notFound } from "next/navigation";
import { headers } from "next/headers";
import Workspace from "../workspace";
import { currentVisitor } from "../lib/visitor-auth";

export const dynamic = "force-dynamic";

export default async function LocalWorkspacePage() {
  const host = (await headers()).get("host") || "";
  if (process.env.JOBBOT_LOCAL_WORKSPACE !== "1" || !/^(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i.test(host)) notFound();
  return <Workspace account={await currentVisitor()} localWorkspace />;
}
