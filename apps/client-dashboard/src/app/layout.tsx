import type { Metadata } from "next";

import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "PourCast — Results",
  description: "Content calendar, engagement analytics, and comment intelligence for your store.",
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
