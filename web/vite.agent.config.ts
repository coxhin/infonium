import { defineConfig, type Plugin } from "vite";

// The page agent (src/pageagent), built alone into the one script that the service writes into
// every kept page it serves and lets run there by its hash: a classic script that imports nothing,
// written as it is read, into the service's own package, where it is kept with the service's code.
// `make agent` builds it there; `make check` builds it elsewhere and fails where the two differ.
const AGENT_FILE = "pageagent.js";
const BUILT_BY =
  "// Built by `make agent` from web/src/pageagent and what it imports; do not edit.";

// What the agent may hold: modules of the app's own, never a package, such as React, KaTeX or
// pdf.js, a stylesheet, a component, or the reader's words, which read the reader's storage as
// they load, and storage throws in a kept page's frame. Nor may its text end the script element it
// is written into, or begin what changes how the page's parser looks for that end.
const OWN_MODULE = /\/web\/src\/[^?]*\.ts$/;
const READER_ALONE = /\/web\/src\/words\.ts$/;
const ENDS_THE_ELEMENT = /<\/script|<!--/i;

function agentAlone(): Plugin {
  return {
    name: "infonium-agent-alone",
    generateBundle(_, bundle) {
      for (const output of Object.values(bundle)) {
        if (output.type !== "chunk") {
          this.error(`The page agent's build gave ${output.fileName}, which is no script.`);
        }
        const foreign = output.moduleIds.filter(
          (module) => !OWN_MODULE.test(module) || READER_ALONE.test(module),
        );
        if (foreign.length > 0) {
          this.error(`The page agent holds what is the reader's alone: ${foreign.join(", ")}.`);
        }
        if (ENDS_THE_ELEMENT.test(output.code)) {
          this.error("The page agent's text holds </script or <!--: write the < by its number.");
        }
      }
    },
  };
}

export default defineConfig({
  plugins: [agentAlone()],
  build: {
    lib: {
      entry: "src/pageagent/agent.ts",
      formats: ["iife"],
      name: "infoniumPageAgent",
      fileName: () => AGENT_FILE,
    },
    outDir: "../src/infonium",
    emptyOutDir: false,
    copyPublicDir: false,
    minify: false,
    rolldownOptions: { output: { banner: BUILT_BY } },
  },
});
