import Hero from "@/pages/home/Hero";
import HistorySection from "@/pages/home/HistorySection";
import AboutSection from "@/pages/home/AboutSection";
import HowItWorksSection from "@/pages/home/HowItWorksSection";
import FaqSection from "@/pages/home/FaqSection";

export default function HomePage() {
  return (
    <>
      <Hero />
      <HistorySection />
      <AboutSection />
      <HowItWorksSection />
      <FaqSection />
    </>
  );
}