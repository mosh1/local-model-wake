import { spawn } from "node:child_process"
import { fileURLToPath } from "node:url"

const modelwake = fileURLToPath(new URL("../bin/modelwake", import.meta.url))

const up = (baseURL: string) =>
  fetch(new URL("/health", baseURL), { signal: AbortSignal.timeout(5000) }).then((r) => r.ok, () => false)

/** Returns once the server behind baseURL takes requests, starting it if it is down. */
export async function ensure(baseURL: string): Promise<void> {
  if (await up(baseURL)) return
  await new Promise<void>((resolve, reject) => {
    const child = spawn("/bin/zsh", ["-f", modelwake, "ensure"], { stdio: ["ignore", "ignore", "pipe"] })
    let message = ""
    child.stderr.on("data", (chunk) => (message += chunk))
    child.on("error", reject)
    child.on("close", (code) => (code === 0 ? resolve() : reject(new Error(message.trim() || "modelwake failed"))))
  })
  if (!(await up(baseURL)))
    throw new Error(`modelwake: the server is up, but not at ${baseURL}. Set the same port there and in ~/.config/modelwake/settings`)
}
