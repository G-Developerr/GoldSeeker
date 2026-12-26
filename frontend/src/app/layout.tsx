import type { Metadata, Viewport } from "next";
import { DeviceApp } from "@/components/device-app";
import { SPLASH } from "@/lib/splash";
import { BASE } from "@/lib/where";
import "./globals.css";

export const metadata: Metadata = {
  title: "GoldSeeker",
  description: "Προσωπική πλατφόρμα έρευνας κρυπτονομισμάτων και οικονομικής διαχείρισης",
  robots: { index: false, follow: false },
  // Phone and tablet: the installed app looks and opens like any other (own icon, no address bar).
  manifest: `${BASE}/manifest.webmanifest`,
  appleWebApp: { capable: true, title: "GoldSeeker", statusBarStyle: "black", startupImage: SPLASH },
  // Amounts and dates must not turn into phone links.
  formatDetection: { telephone: false, date: false, address: false, email: false },
};

export const viewport: Viewport = {
  themeColor: "#07080b",
  viewportFit: "cover",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="el" className="h-full antialiased">
      <body className="min-h-full">
        {children}
        <DeviceApp />
      </body>
    </html>
  );
}
