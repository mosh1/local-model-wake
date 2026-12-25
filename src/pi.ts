// Pi extension: starts the local model server before a request to it.
import { ensure } from "./ensure.ts"

export default (pi: any) => {
  // Not before_provider_request: that one is skipped for compaction and branch summaries.
  pi.on("before_provider_headers", async (_event: unknown, ctx: any) => {
    if (ctx.model?.provider === "llamacpp") await ensure(ctx.model.baseUrl)
  })
}
