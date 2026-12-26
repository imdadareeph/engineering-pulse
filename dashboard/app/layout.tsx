import "./globals.css";
import type { ReactNode } from "react";
import { Fredoka, Nunito, Roboto_Mono } from "next/font/google";
import { AppShell } from "./components/AppShell";
import { remoteBannerText } from "./banner-text.mjs";
import { loadAbout } from "./lib/llm";
import { loadPulseStatus } from "./lib/reports";

const fredoka = Fredoka({
  subsets: ["latin"],
  weight: ["500", "600", "700"],
  variable: "--font-headline-loaded",
  display: "swap",
});

const nunito = Nunito({
  subsets: ["latin"],
  weight: ["400", "600", "700"],
  variable: "--font-body-loaded",
  display: "swap",
});

const robotoMono = Roboto_Mono({
  subsets: ["latin"],
  weight: ["400", "500"],
  variable: "--font-mono-loaded",
  display: "swap",
});

export const metadata = {
  title: "Engineering Pulse",
  description: "Local-first Change Radar, drift, and engineering chat",
};

export default async function RootLayout({ children }: { children: ReactNode }) {
  const status = await loadPulseStatus();
  let banner: string | null = null;
  try {
    banner = remoteBannerText(await loadAbout());
  } catch {
    banner = null;
  }
  return (
    <html lang="en" className={`${fredoka.variable} ${nunito.variable} ${robotoMono.variable}`}>
      <body>
        <AppShell status={status} banner={banner}>
          {children}
        </AppShell>
      </body>
    </html>
  );
}
