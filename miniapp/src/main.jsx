import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { ThemeProvider } from "./context/ThemeContext";
import OrderApp from "./order/OrderApp";
import VerifyApp from "./verify/VerifyApp";
import "./index.css";

function resolveEntryApp() {
  if (typeof window === "undefined") return "main";
  const pathname = window.location.pathname || "";
  if (pathname === "/verify" || pathname.startsWith("/verify/")) {
    return "verify";
  }
  if (pathname === "/order" || pathname.startsWith("/order/")) {
    return "order";
  }
  const params = new URLSearchParams(window.location.search || "");
  if (params.get("app") === "order") return "order";
  if (params.get("app") === "verify") return "verify";
  return "main";
}

const entryApp = resolveEntryApp();

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {entryApp === "verify" ? (
      <ThemeProvider>
        <VerifyApp />
      </ThemeProvider>
    ) : entryApp === "order" ? (
      <ThemeProvider>
        <OrderApp />
      </ThemeProvider>
    ) : (
      <App />
    )}
  </React.StrictMode>
);
