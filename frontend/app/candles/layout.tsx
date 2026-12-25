import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "Dhan Candles",
  description: "What the nightly 1-minute candle download from Dhan is doing, and how far it is.",
};

export default function CandlesLayout({ children }: { children: ReactNode }) {
  return children;
}
