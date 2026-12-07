import "./globals.css";
import type { ReactNode } from "react";
import { RemoteBanner } from "./ui";

export const metadata = {
  title: "Engineering Pulse",
  description: "Change Radar and drift",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <RemoteBanner />
        {children}
      </body>
    </html>
  );
}
