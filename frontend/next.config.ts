import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  // `scripts/ray start` runs the development server, and its badge sat on the screen.
  devIndicators: false,
};

export default config;
