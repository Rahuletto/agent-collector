import { createRoot } from "react-dom/client";
import { App } from "./components/App";

if (typeof document !== "undefined") {
  const root = createRoot(document.getElementById("app")!);
  root.render(<App />);
}

export { App };
