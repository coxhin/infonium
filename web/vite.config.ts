import react from "@vitejs/plugin-react";
import { cpSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, type Plugin } from "vite";

const apiPort = process.env.API_PORT;
if (!apiPort) {
  throw new Error("API_PORT is not set. Start the UI with `make dev` or `make ui`.");
}

// The origin of the host that serves kept pages, where one is set apart: the setting the service
// reads (settings.page_origin), from the environment or the repository's .env file, the
// environment first. The app's frames show pages from there as well as from the app's own origin.
const PAGE_ORIGIN_SETTING = "INFONIUM_PAGE_ORIGIN";
const REPOSITORY = fileURLToPath(new URL("..", import.meta.url));
const WEB_PROTOCOLS = ["http:", "https:"];
const FRAMES_ALLOWED = "frame-src 'self'";

// The origin a setting names, where it names one as the service takes it: http or https, a host,
// and a port where need be, with no path; none where it is not set.
function pageOrigin(given: string | undefined): string | undefined {
  if (given === undefined || given === "") {
    return undefined;
  }
  const address = URL.parse(given);
  if (
    address === null ||
    !WEB_PROTOCOLS.includes(address.protocol) ||
    address.pathname !== "/" ||
    address.search !== "" ||
    address.hash !== "" ||
    address.username !== "" ||
    address.password !== ""
  ) {
    throw new Error(
      `${PAGE_ORIGIN_SETTING}=${given} is not the origin of a web site: give http:// or ` +
        "https:// and a host, with a port if need be, and no path, as https://orig.example.com",
    );
  }
  return address.origin;
}

// Writes the page host's origin into the policy of the app's page, beside its own.
function framesAllowed(origin: string | undefined): Plugin {
  return {
    name: "infonium-frames-allowed",
    transformIndexHtml(html) {
      if (!html.includes(FRAMES_ALLOWED)) {
        throw new Error(`index.html no longer says ${FRAMES_ALLOWED}, where the page host goes.`);
      }
      return origin === undefined
        ? html
        : html.replace(FRAMES_ALLOWED, `${FRAMES_ALLOWED} ${origin}`);
    },
  };
}

// The files pdf.js fetches as a PDF needs them, by their folders in its package: character maps,
// standard fonts, image decoders and a colour profile (pages.tsx). They are served at /pdfjs/:
// the dev server serves them from the package, where they lie, and a build holds a copy of them.
const RENDERER_PACKAGE = "pdfjs-dist";
const RENDERER_FOLDERS = ["cmaps", "standard_fonts", "wasm", "iccs"];
const RENDERER_PATH = new RegExp(`^/pdfjs/(?=(?:${RENDERER_FOLDERS.join("|")})/)`);

function rendererFiles(): Plugin {
  const installed = dirname(
    createRequire(import.meta.url).resolve(`${RENDERER_PACKAGE}/package.json`),
  );
  return {
    name: "renderer-files",
    configureServer(server) {
      server.middlewares.use((request, _, next) => {
        request.url = request.url?.replace(RENDERER_PATH, `/node_modules/${RENDERER_PACKAGE}/`);
        next();
      });
    },
    writeBundle({ dir }) {
      if (dir === undefined) {
        throw new Error("A build is written into a folder.");
      }
      for (const folder of RENDERER_FOLDERS) {
        cpSync(join(installed, folder), join(dir, "pdfjs", folder), { recursive: true });
      }
    },
  };
}

export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
    rendererFiles(),
    framesAllowed(
      pageOrigin(loadEnv(mode, REPOSITORY, PAGE_ORIGIN_SETTING)[PAGE_ORIGIN_SETTING]),
    ),
  ],
  server: {
    proxy: {
      "/api": {
        target: `http://127.0.0.1:${apiPort}`,
        // When the service ends in the middle of a response, the proxy would keep the page's
        // connection open and the page would wait for the rest forever; it is broken off
        // instead, so that the page sees the connection end as it does without the proxy.
        configure: (proxy) => {
          proxy.on("proxyRes", (proxyRes, _, response) => {
            proxyRes.on("close", () => {
              if (!proxyRes.complete) {
                response.destroy();
              }
            });
          });
        },
      },
    },
  },
}));
