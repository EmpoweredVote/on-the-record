import type { Metadata } from "next";
import { Manrope, Geist_Mono } from "next/font/google";
import "./globals.css";
import SiteHeader from "../components/SiteHeader";

// Manrope is the brand typeface, used app-wide. A monospace face is kept only
// for tabular timestamp chips, where digit alignment matters.
const sans = Manrope({
  variable: "--font-sans",
  subsets: ["latin"],
});

const mono = Geist_Mono({
  variable: "--font-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "On The Record",
  description:
    "Searchable, speaker-attributed transcripts of public meetings, synced to the original video.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="en"
      className={`${sans.variable} ${mono.variable}`}
      suppressHydrationWarning
    >
      <head>
        {/* Applied before first paint so the header toggle and page render in the
            correct theme on load — no flash, no toggle/theme desync on the static export.
            A file, not an inline script, so the Content-Security-Policy can forbid inline
            scripts (F6-03). Plain and blocking on purpose: no async, defer or next/script. */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts */}
        <script src="/theme-init.js"></script>
      </head>
      <body>
        <SiteHeader />
        {children}
      </body>
    </html>
  );
}
