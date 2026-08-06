import { ClerkProvider } from "@clerk/nextjs";
import type { Metadata } from "next";

import { clerkEnabled } from "@/lib/auth-mode";

import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "PourCast — Operator Console",
  description: "Approval queue, campaign prompting, and audit for PourCast.",
  // The control room is never indexed.
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const tree = <Providers>{children}</Providers>;

  return (
    <html lang="en">
      <body className="bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
        {clerkEnabled ? <ClerkProvider>{tree}</ClerkProvider> : tree}
      </body>
    </html>
  );
}
