import react from "@vitejs/plugin-react";
import { cpSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { defineConfig, type Plugin } from "vite";

const apiPort = process.env.API_PORT;
if (!apiPort) {
  throw new Error("API_PORT is not set. Start the UI with `make dev` or `make ui`.");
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

export default defineConfig({
  plugins: [react(), rendererFiles()],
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
});
