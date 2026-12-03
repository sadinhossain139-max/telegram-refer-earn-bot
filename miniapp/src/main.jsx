import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { ThemeProvider } from "./context/ThemeContext";
import OrderApp from "./order/OrderApp";
import "./index.css";

function isOrderPortalRoute() {
  if (typeof window === "undefined") return false;
  const pathname = window.location.pathname || "";
  if (pathname === "/order" || pathname.startsWith("/order/")) {
    return true;
  }
  const params = new URLSearchParams(window.location.search || "");
  return params.get("app") === "order";
}

const showOrderPortal = isOrderPortalRoute();

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    {showOrderPortal ? (
      <ThemeProvider>
        <OrderApp />
      </ThemeProvider>
    ) : (
      <App />
    )}
  </React.StrictMode>
);
