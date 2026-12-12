import { currentVisitor } from "./lib/visitor-auth";
import LoginForm from "./login/form";
import Workspace from "./workspace";

export const dynamic = "force-dynamic";

export default async function Home() {
  const account = await currentVisitor();
  return account ? <Workspace key={account.email} account={account} /> : <LoginForm />;
}
