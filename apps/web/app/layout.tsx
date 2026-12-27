import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import { AppShell } from "@/components/AppShell";

import "maplibre-gl/dist/maplibre-gl.css";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Nigeria Weather Intelligence",
    template: "%s · Nigeria Weather Intelligence",
  },
  description:
    "Independent, free, model-based weather intelligence for Nigeria's 36 states and the Federal Capital Territory, built on NOAA GFS and ECMWF IFS open data.",
  applicationName: "Nigeria Weather Intelligence",
};

export const viewport: Viewport = {
  themeColor: "#060d1a",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
