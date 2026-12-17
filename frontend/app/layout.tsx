import type { Metadata, Viewport } from "next";

import ChatWorkspace from "@/components/ChatWorkspace";

import "./globals.css";

export const metadata: Metadata = {
  title: "考公私塾 · 个人备考多智能体",
  description: "辅导员、资料、出卷、改卷、督导协同的个人考公学习系统",
  manifest: "/manifest.webmanifest",
  icons: {
    // 用全新文件名，避免浏览器和 iOS 继续用缓存的旧「公」图标
    icon: [
      { url: "/app-icon-192.png", sizes: "192x192", type: "image/png" },
      {
        url: "/favicon.ico",
        sizes: "16x16 32x32 48x48",
        type: "image/x-icon",
      },
    ],
    apple: "/app-icon-180.png",
  },
  appleWebApp: {
    capable: true,
    title: "考公私塾",
    statusBarStyle: "default",
  },
};

export const viewport: Viewport = {
  themeColor: "#f7f4ee",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN">
      <body>
        <ChatWorkspace>{children}</ChatWorkspace>
      </body>
    </html>
  );
}
