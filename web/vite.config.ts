import react from "@vitejs/plugin-react";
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

export default defineConfig(({ mode }) => ({
  plugins: [
    react(),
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
