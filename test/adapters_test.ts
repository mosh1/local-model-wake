// Each adapter must start the server for its provider, leave others alone, and report a failed start.
import assert from "node:assert/strict"
import { execFileSync } from "node:child_process"
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { createServer } from "node:net"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { after, beforeEach, test } from "node:test"
import { ensure } from "../src/ensure.ts"
import opencode from "../src/opencode.ts"
import pi from "../src/pi.ts"

const repo = join(import.meta.dirname, "..")
const root = mkdtempSync(join(tmpdir(), "modelwake-"))
const config = join(root, "config/modelwake")
const port = await new Promise<number>((resolve) => {
  const s = createServer().listen(0, "127.0.0.1", () => {
    const { port } = s.address() as { port: number }
    s.close(() => resolve(port))
  })
})
const baseURL = `http://127.0.0.1:${port}/v1`
Object.assign(process.env, {
  XDG_CONFIG_HOME: join(root, "config"),
  XDG_STATE_HOME: join(root, "state"),
})
mkdirSync(config, { recursive: true })
writeFileSync(join(root, "fake.json"), "{}")
writeFileSync(join(config, "settings"), `PORT=${port}\nLLAMA_SERVER='${repo}/test/llama-server'\n`)

const up = () => fetch(`http://127.0.0.1:${port}/health`).then((r) => r.ok, () => false)
const stop = () => execFileSync(join(repo, "bin/modelwake"), ["stop"])

// The hook as each agent would call it for a request to this provider.
const adapters: Record<string, (provider: string) => Promise<void>> = {
  opencode: async (provider) => {
    let hook: any, filter: any
    opencode.setup({ session: { hook: (name: string, h: any, f: any) => (assert.equal(name, "model.request"), (hook = h), (filter = f)) } })
    if (provider === filter.providerID) await hook({ baseURL })
  },
  pi: async (provider) => {
    let hook: any
    pi({ on: (name: string, h: any) => (assert.equal(name, "before_provider_headers"), (hook = h)) })
    await hook({ headers: {} }, { model: { provider, baseUrl: baseURL } })
  },
}

beforeEach(() => {
  stop()
  writeFileSync(join(config, "models.ini"), "version = 1\n")
})
after(() => {
  stop()
  rmSync(root, { recursive: true })
})

for (const [name, request] of Object.entries(adapters)) {
  test(`${name}: starts the server for llamacpp`, async () => {
    await request("llamacpp")
    assert.ok(await up())
    await request("llamacpp")
  })
  test(`${name}: ignores other providers`, async () => {
    await request("anthropic")
    assert.ok(!(await up()))
  })
  test(`${name}: passes on why the server did not start`, async () => {
    rmSync(join(config, "models.ini"))
    await assert.rejects(request("llamacpp"), /models\.ini does not exist/)
  })
}

test("a provider with another port is reported", async () => {
  await assert.rejects(ensure("http://127.0.0.1:9/v1"), /not at http:\/\/127\.0\.0\.1:9\/v1/)
})

test("opencode: the provider name is an option", () => {
  let filter: any
  opencode.setup({ options: { provider: "local" }, session: { hook: (_: string, __: any, f: any) => (filter = f) } })
  assert.equal(filter.providerID, "local")
})
