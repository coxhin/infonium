import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./tokens.css";
import "./shared.css";
import { App } from "./app";
import "./styles.css";

const root = document.getElementById("root");
if (root === null) {
  throw new Error("index.html has no #root element");
}
createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
