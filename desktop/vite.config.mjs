import { defineConfig } from "vite";
import { fileURLToPath, URL } from "node:url";
import { copyFileSync, mkdirSync, readdirSync } from "node:fs";
import { join } from "node:path";
import react from "@vitejs/plugin-react";

const desktop = fileURLToPath(new URL("./", import.meta.url));

export default defineConfig({
  base: "./",
  resolve: { alias: { "@": fileURLToPath(new URL("../web/src", import.meta.url)) }, dedupe: ["react", "react-dom"] },
  plugins: [react(), {
    name: "desktop-local-fonts",
    transform(code, id) {
      if (id.replaceAll("\\", "/").endsWith("/web/src/app/globals.css")) {
        return code.replace(/^@import url\([^\n]+\);\s*/m, "");
      }
    },
  }, {
    name: "desktop-offline-ocr",
    closeBundle() {
      const modules = join(desktop, "node_modules");
      const output = join(desktop, "ui-dist", "ocr");
      const tesseract = join(modules, "tesseract.js");
      const core = join(modules, "tesseract.js-core");
      const openCv = join(modules, "@techstark", "opencv-js");
      mkdirSync(output, { recursive: true });
      copyFileSync(join(openCv, "dist", "opencv.js"), join(output, "opencv.js"));
      copyFileSync(join(openCv, "LICENSE"), join(output, "OpenCV-LICENSE.txt"));
      for (const file of ["worker.min.js", "worker.min.js.LICENSE.txt"]) {
        copyFileSync(join(tesseract, "dist", file), join(output, file));
      }
      for (const file of readdirSync(core).filter(name => name.endsWith("-lstm.wasm.js"))) {
        copyFileSync(join(core, file), join(output, file));
      }
      copyFileSync(join(tesseract, "LICENSE.md"), join(output, "Tesseract.js-LICENSE.txt"));
      copyFileSync(join(core, "LICENSE"), join(output, "Tesseract.js-core-LICENSE.txt"));
      for (const language of ["tha", "eng"]) {
        const model = language + ".traineddata.gz";
        copyFileSync(join(modules, "@tesseract.js-data", language, "4.0.0_best_int", model), join(output, model));
      }
    },
  }],
  build: { outDir: "ui-dist", emptyOutDir: true, target: "es2022" },
});
