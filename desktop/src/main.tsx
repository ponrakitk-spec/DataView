import React from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/manrope";
import "@fontsource/ibm-plex-sans-thai/thai-400.css";
import "@fontsource/ibm-plex-sans-thai/thai-500.css";
import "@fontsource/ibm-plex-sans-thai/thai-600.css";
import "@fontsource/ibm-plex-sans-thai/thai-700.css";
import "@/app/globals.css";
import "./desktop.css";
import Home from "@/app/page";

window.__DATAVIEW_DESKTOP__ = true;
window.__DATAVIEW_READ_CARD__ = async (image, stats) => (await import("./card-ocr")).readCard(image, stats);
createRoot(document.getElementById("root")!).render(<Home />);
