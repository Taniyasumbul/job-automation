import "./globals.css";

export const metadata = {
  title: "Job Automation",
  description: "Resume-driven search and application review",
};

export default function RootLayout({ children }) {
  return <html lang="en"><body>{children}</body></html>;
}
