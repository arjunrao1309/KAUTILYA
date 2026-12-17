import { readFileSync, writeFileSync } from "node:fs";

const [display, body, mono] = process.argv.slice(2);
if (!display || !body || !mono) {
  console.error('Usage: node scripts\\set-fonts.mjs "Display font" "Body font" "Mono font"');
  process.exit(1);
}

const family = (name) => name.trim().replace(/\s+/g, "+") + ":400,500,600,700";
const href =
  "https://fonts.googleapis.com/css?family=" +
  [display, body, mono].map(family).join("|") +
  "&display=swap";

const block = [
  "<!-- fonts:start -->",
  '    <link rel="preconnect" href="https://fonts.googleapis.com" />',
  '    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />',
  `    <link rel="stylesheet" href="${href}" />`,
  "    <!-- fonts:end -->",
].join("\n");

const html = readFileSync("index.html", "utf8");
writeFileSync(
  "index.html",
  html.replace(/<!-- fonts:start -->[\s\S]*?<!-- fonts:end -->/, () => block),
);

const css = `@theme {
  --font-display: "${display.trim()}", Georgia, serif;
  --font-sans: "${body.trim()}", ui-sans-serif, system-ui, sans-serif;
  --font-mono: "${mono.trim()}", ui-monospace, Consolas, monospace;
}
`;
writeFileSync("src/styles/fonts.css", css);

console.log("Fonts set ->", display, "|", body, "|", mono);