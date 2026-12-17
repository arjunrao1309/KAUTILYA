import { APP_NAME, APP_TAGLINE, ORG_FULL_NAME } from "@/utils/constants";

export default function Hero() {
  return (
    <section aria-labelledby="hero-title" className="relative w-full overflow-hidden border-b border-ink-900 bg-ink-950">
      <img
        src="/hero.jpg"
        onError={(e) => {
          e.currentTarget.onerror = null;
          e.currentTarget.src = "/hero.svg";
        }}
        alt="KAUTILYA Citizen Portal"
        className="block h-auto min-h-[72vh] w-full object-cover object-center"
      />

      <div className="absolute inset-0 bg-ink-950/55" aria-hidden="true" />

      <div className="absolute inset-0 flex items-center justify-center px-6 text-center">
        <div className="mx-auto max-w-4xl">
          <p className="font-mono text-xs uppercase tracking-[0.24em] text-saffron-400">
            {ORG_FULL_NAME}
          </p>

          <h1
            id="hero-title"
            className="mt-4 text-5xl font-bold tracking-[-0.03em] text-white sm:text-7xl lg:text-8xl"
          >
            {APP_NAME}
          </h1>

          <p className="mx-auto mt-4 max-w-2xl text-lg font-normal text-ink-100 sm:text-xl">
            {APP_TAGLINE}
          </p>

          <div className="mt-8 flex flex-wrap items-center justify-center gap-4">
            <a
              href="/register"
              className="bg-saffron-400 px-6 py-3 text-sm font-semibold text-ink-950 transition hover:bg-saffron-300"
            >
              Register to report
            </a>
            <a
              href="#how-it-works"
              className="border border-white/30 bg-ink-950/60 px-6 py-3 text-sm font-medium text-white backdrop-blur-sm transition hover:border-white hover:bg-ink-950/80"
            >
              How it works
            </a>
          </div>
        </div>
      </div>
    </section>
  );
}