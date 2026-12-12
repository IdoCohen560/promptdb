import type { Metadata } from "next";
import { IBM_Plex_Mono, Inter } from "next/font/google";
import "./globals.css";

const plexMono = IBM_Plex_Mono({
  weight: ["400", "500", "600"],
  subsets: ["latin"],
  variable: "--font-plex-mono",
  display: "swap",
});

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const DESCRIPTION =
  "A text-to-SQL agent that reads your schema, writes a read-only query, self-corrects, and explains the result. 69.3% on Spider dev.";

export const metadata: Metadata = {
  metadataBase: new URL("https://promptdb-ai.vercel.app"),
  title: "PromptDB — ask your database in English",
  description: DESCRIPTION,
  openGraph: { title: "PromptDB — ask your database in English", description: DESCRIPTION, type: "website" },
  twitter: { card: "summary_large_image" },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${plexMono.variable} ${inter.variable}`}>
      <body>{children}</body>
    </html>
  );
}
