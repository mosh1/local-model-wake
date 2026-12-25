# local-model-wake

This is how I run local models from [T3 Code](https://t3.codes). I pick one like any other model and send a prompt, and llama.cpp starts by itself. When I stop using it, the model is unloaded and the server exits. In between, nothing runs: no daemon, no proxy, no model in memory.

T3 Code is a control plane for coding agents: it drives an agent such as [OpenCode](https://opencode.ai) or [Pi](https://pi.dev), and the agent talks to the model. local-model-wake plugs into the agent, so it does not depend on T3 Code. It works the same in any other app that drives OpenCode or Pi, and in their own terminals. Other tools can run `modelwake ensure` before they send a request.

It is one shell script and a small plugin for each agent, for macOS.

- **Starts on the prompt.** The plugin runs just before a request to your local provider. Opening the agent or prompting another provider starts nothing.
- **Any model you have configured.** One llama.cpp server loads the model the request names, and swaps it when you switch.
- **Exits when idle.** After 3 hours by default.
- **One server.** Several sessions, or OpenCode and Pi together, share it.

## Install

You need macOS 15 or later and [llama.cpp](https://github.com/ggml-org/llama.cpp) (`brew install llama.cpp`).

**1. List your models** in `~/.config/modelwake/models.ini`, one section each. The section name is the model's ID, the keys are `llama-server` flags. See [examples/models.ini](examples/models.ini).

```ini
version = 1

[qwen4-35b-a3b]
model = /Users/you/models/Qwen4-35B-A3B-Q8_0.gguf
ctx-size = 131072
```

**2. Add the plugin** and a provider named `llamacpp` that lists the same model IDs.

| | Plugin | Provider |
|---|---|---|
| OpenCode 2 | `opencode plugin add github:mosh1/local-model-wake` | in `~/.config/opencode/opencode.jsonc`, see [examples/opencode.jsonc](examples/opencode.jsonc) |
| Pi | `pi install git:github.com/mosh1/local-model-wake` | in `~/.pi/agent/models.json`, see [examples/pi-models.json](examples/pi-models.json) |

**3. Pick the model and send a prompt.** In T3 Code, turn on the OpenCode or Pi provider in the settings first. The first answer takes as long as the model needs to load.

To have the `modelwake` command as well: `npm install -g --allow-git=root github:mosh1/local-model-wake`

## Use

```
modelwake stop      free the memory now
modelwake ensure    start the server for something else that uses http://127.0.0.1:8001/v1
```

- Cancel a running prompt before `modelwake stop`. Agents retry a reply that is cut off, which starts the server again.
- Run `modelwake ensure` right before each use. A server that gets no request exits after a minute.
- Changes to `models.ini` or `settings` apply the next time the server starts, so run `modelwake stop` before changing them.

The idle time, port, number of models kept in memory and the path to `llama-server` can be changed in `~/.config/modelwake/settings`, see [examples/settings](examples/settings). A different port also has to go into the provider's URL. In OpenCode the provider can have another name if the plugin is told:

```jsonc
"plugins": [{ "package": "github:mosh1/local-model-wake", "options": { "provider": "my-name" } }]
```

If something does not work, the server's log is `~/.local/state/modelwake/server.log`. `XDG_CONFIG_HOME` and `XDG_STATE_HOME` are respected if you set them.

## How it works

1. OpenCode's `model.request` hook, or Pi's `before_provider_headers`, runs before each request and can make it wait. The plugin checks the server's `/health` and runs `modelwake ensure` if it is down.
2. `ensure` starts `llama-server` in [router mode](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#using-multiple-models), in a session of its own so that it outlives the agent. It runs under a lock held by `lockf`, which keeps it to one server and tells `modelwake stop` which process is its own.
3. llama.cpp unloads a model that has been idle, but has no option to exit. A small loop next to the server watches for that and stops it once no model has been in memory for a minute.

A prompt that arrives while the server is shutting down fails its first attempt. Both agents retry, and the retry starts the server again.

## Limits

- macOS only. It relies on `lockf`, and on `zsh` and `jq` as they come with the system.
- With one model in memory, a prompt to a second model waits until the first has finished answering.
- The server listens on localhost without an API key, so any program on your Mac can use it.
- It does not download models.

Tested with llama.cpp 1.2.0 (Homebrew's version) and b13677, OpenCode 2.6.7 and Pi 1.11.0.

## Alternatives

[llama-swap](https://github.com/mostlygeek/llama-swap) does much more and works with any engine and any client. It is a proxy that keeps running, which costs next to nothing. Use it unless you want nothing running at all.

## Develop

`npm test` runs the script through a table of states and events, and both plugins, against a stand-in for `llama-server`. No model is needed.

## License

MIT
