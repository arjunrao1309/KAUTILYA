import type { ReactNode } from "react";
import TopBar from "@/components/TopBar";
import Footer from "@/components/Footer";

export default function PublicLayout({ children }: { children: ReactNode }) {
  return (
    <div id="top" className="flex min-h-screen flex-col bg-surface text-fg">
      <TopBar />
      <main className="flex-1">{children}</main>
      <Footer />
    </div>
  );
}