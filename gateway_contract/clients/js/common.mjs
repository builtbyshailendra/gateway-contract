// Shared by the JavaScript clients: settings, the scenario's data, and output.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const data = JSON.parse(readFileSync(fileURLToPath(new URL("./scenarios.json", import.meta.url)), "utf8"));

export const S = {
  baseURL: process.env.GC_BASE_URL,
  model: process.env.GC_MODEL,
  apiKey: process.env.GC_API_KEY || "gateway-contract",
  headers: { "X-Contract-Case": process.env.GC_CASE || "" },
  ...data,
  tooLongPrompt: () => "word ".repeat(data.tooLongWords),
};

export async function main(run) {
  const scenario = process.argv[2];
  let seen;
  try {
    seen = await run(scenario);
  } catch (e) {
    seen = { error: errorOf(e) };
  }
  process.stdout.write(JSON.stringify(seen) + "\n");
}

export function errorOf(e) {
  const inner = e?.lastError ?? e?.cause;
  const status = e?.status ?? e?.statusCode ?? (inner ? errorOf(inner).status : undefined);
  return {
    type: e?.constructor?.name ?? typeof e,
    status: Number.isInteger(status) ? status : null,
    message: String(e?.message ?? e),
    at: (e?.stack || "").split("\n").find((l) => l.includes("node_modules"))?.trim().replace(/^.*node_modules\//, "") ?? "",
  };
}
