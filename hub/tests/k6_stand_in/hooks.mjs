// Node's module hooks for `driver.mjs`: each `k6` module `run.js` imports resolves to the stand-in
// the driver keeps in `globalThis.__k6`, so the script itself runs under node, unchanged.
const MODULES = {
  k6: "export const sleep = globalThis.__k6.sleep;",
  "k6/http": "export default globalThis.__k6.http;",
  "k6/crypto": "export default globalThis.__k6.crypto;",
  "k6/execution": "export default globalThis.__k6.execution;",
  "k6/data": "export const SharedArray = globalThis.__k6.SharedArray;",
  "k6/metrics":
    "export const Counter = globalThis.__k6.Counter; export const Trend = globalThis.__k6.Trend;",
};
const SCHEME = "k6-stand-in:";

export async function resolve(specifier, context, next) {
  if (Object.hasOwn(MODULES, specifier)) return { url: SCHEME + specifier, shortCircuit: true };
  return next(specifier, context);
}

export async function load(url, context, next) {
  if (url.startsWith(SCHEME)) {
    return { format: "module", source: MODULES[url.slice(SCHEME.length)], shortCircuit: true };
  }
  return next(url, context);
}
