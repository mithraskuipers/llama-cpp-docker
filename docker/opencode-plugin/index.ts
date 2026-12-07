import { Model, Plugin, Provider } from "@opencode/plugin"
import { readFile } from "node:fs/promises"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

type Settings = { baseURL: string; context: number; routerMode: boolean; wslHost?: boolean; networkMode?: string }
type LlamaModel = { id?: string; name?: string; architecture?: { input_modalities?: string[] } }
let lastDiscoveryError = ""

async function readSettings(): Promise<Settings> {
  const file = join(dirname(fileURLToPath(import.meta.url)), "llama-cpp-discovery.settings.json")
  const parsed = JSON.parse(await readFile(file, "utf8")) as Partial<Settings>
  const baseURL = typeof parsed.baseURL === "string" ? parsed.baseURL.replace(/\/$/, "") : "http://127.0.0.1:8080"
  const context = Number.isFinite(parsed.context) && Number(parsed.context) >= 512 ? Number(parsed.context) : 8192
  return {
    baseURL,
    context,
    routerMode: parsed.routerMode === true,
    wslHost: parsed.wslHost === true,
    networkMode: typeof parsed.networkMode === "string" ? parsed.networkMode : "nat",
  }
}

async function currentWslHost(settings: Settings): Promise<string> {
  const parsed = new URL(settings.baseURL)
  const port = parsed.port || "8080"
  if (settings.networkMode === "mirrored") return `http://127.0.0.1:${port}`

  try {
    const routes = await readFile("/proc/net/route", "utf8")
    for (const line of routes.split(/\r?\n/).slice(1)) {
      const [, destination, gateway] = line.trim().split(/\s+/)
      if (destination !== "00000000" || !gateway || gateway === "00000000" || !/^[0-9a-f]{8}$/i.test(gateway)) continue
      const bytes = gateway.match(/../g)
      if (!bytes) continue
      const address = bytes.reverse().map((byte) => Number.parseInt(byte, 16)).join(".")
      if (address !== "0.0.0.0") return `http://${address}:${port}`
    }
  } catch {
    // Older WSL installations may not expose the route table in this format.
  }

  try {
    const resolv = await readFile("/etc/resolv.conf", "utf8")
    const nameserver = resolv.match(/^\s*nameserver\s+((?:\d{1,3}\.){3}\d{1,3})\s*$/m)?.[1]
    if (nameserver) return `http://${nameserver}:${port}`
  } catch {
    // Fall back to the address saved by setup if WSL networking files are unavailable.
  }
  return settings.baseURL
}

async function requestModels(settings: Settings) {
  const { baseURL, context } = settings
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 4000)
  try {
    let response: Response
    let payload: any
    let rows: LlamaModel[]
    if (settings.routerMode) {
      response = await fetch(`${baseURL}/models`, { signal: controller.signal })
      payload = response.ok ? await response.json() : null
      rows = Array.isArray(payload?.data) ? payload.data : []
    } else rows = []
    if (!settings.routerMode || rows.length === 0) {
      response = await fetch(`${baseURL}/v1/models`, { signal: controller.signal })
      if (!response.ok) return null
      payload = await response.json()
      rows = Array.isArray(payload?.data) ? payload.data : []
    }
    const providerID = Provider.ID.make("llama-cpp")
    const models = new Map<string, ReturnType<typeof Model.Info.default>>()
    for (const row of rows) {
      if (typeof row?.id !== "string" || row.id.length === 0) continue
      const base = Model.Info.default(providerID, Model.ID.make(row.id))
      const modalities = row.architecture?.input_modalities
      const input: Array<"text" | "image"> = Array.isArray(modalities) && modalities.includes("image") ? ["text", "image"] : ["text"]
      models.set(row.id, {
        ...base,
        name: typeof row.name === "string" && row.name ? row.name : row.id,
        limit: { ...base.limit, context, output: Math.min(context, 8192) },
        capabilities: { ...base.capabilities, tools: true, input, output: ["text"] },
      })
    }
    lastDiscoveryError = ""
    return [...models.values()]
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    if (message !== lastDiscoveryError) {
      console.error(`[llama.cpp model discovery] Could not read models from ${baseURL}: ${message}`)
      lastDiscoveryError = message
    }
    return null
  } finally {
    clearTimeout(timeout)
  }
}

export default Plugin.define({
  id: "llama-cpp.model-discovery",
  async setup(ctx) {
    const settings = await readSettings()
    if (settings.wslHost) settings.baseURL = await currentWslHost(settings)
    const providerID = Provider.ID.make("llama-cpp")
    let models = await requestModels(settings) ?? []
    const providerRegistration = await ctx.provider.transform((editor) => {
      editor.add({
        info: {
          ...Provider.Info.empty(providerID),
          name: "llama.cpp",
          activation: "enabled",
          package: "@opencode/ai/providers/openai-compatible",
          settings: { baseURL: `${settings.baseURL}/v1` },
        },
        models,
      })
    })

    const refresh = async () => {
      const updated = await requestModels(settings)
      if (updated === null) return
      models = updated
      await ctx.provider.reload()
    }
    const timer = setInterval(() => void refresh().catch(console.error), 30_000)
    return async () => {
      clearInterval(timer)
      await providerRegistration.dispose()
    }
  },
})
