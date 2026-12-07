import "./globals.css";
import type { ReactNode } from "react";

export const metadata = {
  title: "Engineering Pulse",
  description: "Change Radar and drift",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
