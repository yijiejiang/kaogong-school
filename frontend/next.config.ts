import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

export default function nextConfig(phase: string): NextConfig {
  if (phase !== PHASE_DEVELOPMENT_SERVER) return {};

  // Next sets PORT before starting the dev router, including for --port.
  // Separate dev servers and production builds must not share Webpack output.
  const port = process.env.PORT ?? "";
  return { distDir: `.next-dev/${/^\d+$/.test(port) ? port : "3000"}` };
}
