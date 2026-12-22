import js from "@eslint/js"
import ts from "typescript-eslint"
import { defineConfig } from "eslint/config"

export default defineConfig(
  { ignores: ["dist/**", "src/api.d.ts", "test-results/**", "playwright-report/**"] },
  js.configs.recommended,
  { files: ["**/*.{ts,tsx}"], extends: [ts.configs.recommended] },
  { files: ["api.mjs"], languageOptions: { globals: { process: "readonly" } } },
)
