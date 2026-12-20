import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  // `scripts/ray start` runs the development server, and its badges sat on the screen.
  devIndicators: { appIsrStatus: false, buildActivity: false },
};

export default config;
