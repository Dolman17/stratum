import "@fontsource/geist-sans/latin-400.css";
import "@fontsource/geist-sans/latin-500.css";
import "@fontsource/geist-sans/latin-600.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "@fontsource/source-serif-4/latin-400.css";
import "@fontsource/source-serif-4/latin-400-italic.css";
import "@fontsource/source-serif-4/latin-600.css";
import "./app.css";
import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./app";
import { client, ToastProvider } from "./lib/data";

document.documentElement.dataset.theme = localStorage.getItem("theme") ?? "dark";
createRoot(document.getElementById("root")!).render(
  <StrictMode><QueryClientProvider client={client}><BrowserRouter><ToastProvider><App /></ToastProvider></BrowserRouter></QueryClientProvider></StrictMode>,
);
