// OpenCode plugin: starts the local model server before a request to it.
import { ensure } from "./ensure.ts"

export default {
  id: "modelwake",
  setup: (ctx: any) =>
    ctx.session.hook("model.request", (event: { baseURL: string }) => ensure(event.baseURL), {
      providerID: ctx.options?.provider ?? "llamacpp",
    }),
}
