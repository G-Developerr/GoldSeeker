import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "GoldSeeker",
  description: "Προσωπική πλατφόρμα έρευνας κρυπτονομισμάτων και οικονομικής διαχείρισης",
  robots: { index: false, follow: false },
};

export const viewport: Viewport = {
  themeColor: "#07080b",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="el" className="h-full antialiased">
      <body className="min-h-full">{children}</body>
    </html>
  );
}
