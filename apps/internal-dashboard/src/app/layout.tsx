import type { Metadata } from "next";

import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "PourCast — Operator Console",
  description: "Approval queue, campaign prompting, and audit for PourCast.",
  // The control room is never indexed.
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="bg-canvas text-ink">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
