import js from "@eslint/js";
import tseslint from "typescript-eslint";

/** Shared flat config for the framework-free workspace packages. The Next.js apps extend
 *  `next/core-web-vitals` instead, which already includes these rules. */
export default tseslint.config(
  { ignores: ["dist/**", "node_modules/**", "src/generated/**"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    rules: {
      "@typescript-eslint/consistent-type-imports": [
        "error",
        { prefer: "type-imports", fixStyle: "inline-type-imports" },
      ],
    },
  },
);
