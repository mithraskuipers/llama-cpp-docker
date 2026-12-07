import { Model, Plugin, Provider } from "@opencode/plugin"
import { readFile } from "node:fs/promises"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

type Settings = { baseURL: string; context: number; routerMode: boolean; wslHost?: boolean; networkMode?: string }
type LlamaModel = {
  id?: string
  name?: string
  architecture?: { input_modalities?: string[] }
  capabilities?: { tools?: boolean }
  chat_template_tool_use?: unknown
}
let lastDiscoveryError = ""
let lastDiscoveryResult = ""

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
  const candidates: string[] = []
  const add = (host: string) => {
    const url = `http://${host}:${port}`
    if (!candidates.includes(url)) candidates.push(url)
  }
  if (settings.networkMode === "mirrored") add("127.0.0.1")
  try {
    const routes = await readFile("/proc/net/route", "utf8")
    for (const line of routes.split(/\r?\n/).slice(1)) {
      const [, destination, gateway] = line.trim().split(/\s+/)
      if (destination !== "00000000" || !gateway || gateway === "00000000" || !/^[0-9a-f]{8}$/i.test(gateway)) continue
      const bytes = gateway.match(/../g)
      if (!bytes) continue
      const address = bytes.reverse().map((byte) => Number.parseInt(byte, 16)).join(".")
      if (address !== "0.0.0.0") add(address)
    }
  } catch {
    // Older WSL installations may not expose the route table in this format.
  }

  try {
    const resolv = await readFile("/etc/resolv.conf", "utf8")
    for (const match of resolv.matchAll(/^\s*nameserver\s+((?:\d{1,3}\.){3}\d{1,3})\s*$/gm)) add(match[1])
  } catch {
    // Keep the address saved during setup as a fallback.
  }
  // The host gateway can change after WSL restarts. Probe all known candidates
  // and the saved endpoint so a stale first route cannot hide a working route.
  try {
    const saved = new URL(settings.baseURL)
    add(saved.hostname)
  } catch { }
  if (!candidates.length) add("127.0.0.1")
  for (const baseURL of candidates) {
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 2000)
    try {
      const response = await fetch(`${baseURL}/health`, { signal: controller.signal })
      if (!response.ok) continue
      const endpoints = settings.routerMode ? ["/models", "/v1/models"] : ["/v1/models", "/models"]
      for (const endpoint of endpoints) {
        try {
          const inventory = await fetch(`${baseURL}${endpoint}`, { signal: controller.signal })
          if (!inventory.ok) continue
          const payload = await inventory.json() as { data?: unknown[] }
          if (Array.isArray(payload?.data) && payload.data.length > 0) return baseURL
        } catch { }
      }
    } catch { }
    finally { clearTimeout(timeout) }
  }
  return candidates[0]
}

function hasToolUseTemplate(value: unknown): boolean {
  return value === true || (typeof value === "string" && value.trim().length > 0)
}

async function requestToolSupport(settings: Settings): Promise<boolean> {
  // OpenCode's tool schema must only be sent when llama.cpp has a dedicated
  // tool-use template. Advertising tools for every GGUF makes plain chat
  // models imitate OpenCode's tool syntax in their normal text responses.
  if (settings.routerMode) return false
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 3000)
  try {
    const response = await fetch(`${settings.baseURL}/props`, { signal: controller.signal })
    if (!response.ok) return false
    const props = await response.json() as { chat_template_tool_use?: unknown }
    return hasToolUseTemplate(props.chat_template_tool_use)
  } catch {
    return false
  } finally {
    clearTimeout(timeout)
  }
}

async function requestModels(settings: Settings, serverSupportsTools: boolean) {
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
      const tools = typeof row.capabilities?.tools === "boolean"
        ? row.capabilities.tools
        : hasToolUseTemplate(row.chat_template_tool_use) || serverSupportsTools
      models.set(row.id, {
        ...base,
        name: typeof row.name === "string" && row.name ? row.name : row.id,
        limit: { ...base.limit, context, output: Math.min(context, 8192) },
        capabilities: { ...base.capabilities, tools, input, output: ["text"] },
      })
    }
    lastDiscoveryError = ""
    const result = rows.length === 0 ? "connected-empty" : `connected-${models.size}`
    if (result !== lastDiscoveryResult) {
      console.info(rows.length === 0
        ? `[llama.cpp model discovery] Connected to ${baseURL}, but the server reported no models. Start llama.cpp with a model loaded.`
        : `[llama.cpp model discovery] Found ${models.size} model(s) at ${baseURL}.`)
      lastDiscoveryResult = result
    }
    return [...models.values()]
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    if (message !== lastDiscoveryError) {
      console.error(`[llama.cpp model discovery] Could not read models from ${baseURL}: ${message}`)
      lastDiscoveryError = message
    }
    lastDiscoveryResult = ""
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
    let serverSupportsTools = await requestToolSupport(settings)
    let models = await requestModels(settings, serverSupportsTools) ?? []
    if (models.length > 0) {
      console.info(settings.routerMode
        ? "[llama.cpp model discovery] Router models only receive OpenCode tools when their model metadata explicitly declares support."
        : serverSupportsTools
          ? "[llama.cpp model discovery] The active llama.cpp chat template supports OpenCode tools."
          : "[llama.cpp model discovery] No tool-use chat template was detected; OpenCode tools are disabled for this model to keep ordinary chat responses clean.")
    }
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

    let refreshing = false
    const refresh = async () => {
      if (refreshing) return
      refreshing = true
      try {
        // WSL NAT can assign a different Windows-host gateway after networking
        // restarts. Resolve it for every inventory refresh, not just at startup.
        const activeSettings = settings.wslHost
          ? { ...settings, baseURL: await currentWslHost(settings) }
          : settings
        const updatedToolSupport = await requestToolSupport(activeSettings)
        const updated = await requestModels(activeSettings, updatedToolSupport)
        if (updated === null) return
        const endpointChanged = settings.baseURL !== activeSettings.baseURL
        const inventoryChanged = updated.length !== models.length || updated.some((model) => !models.some((old) => old.id === model.id))
        const toolSupportChanged = updatedToolSupport !== serverSupportsTools
        if (endpointChanged) console.info(`[llama.cpp model discovery] WSL route changed; using ${activeSettings.baseURL}.`)
        if ((toolSupportChanged || inventoryChanged) && updated.length > 0) {
          console.info(activeSettings.routerMode
            ? "[llama.cpp model discovery] Router model inventory refreshed; tool support follows explicit per-model metadata."
            : updatedToolSupport
              ? "[llama.cpp model discovery] The active llama.cpp chat template supports OpenCode tools."
              : "[llama.cpp model discovery] OpenCode tools are disabled because the active model has no tool-use chat template.")
        }
        settings.baseURL = activeSettings.baseURL
        serverSupportsTools = updatedToolSupport
        if (inventoryChanged) {
          console.info(`[llama.cpp model discovery] Model list updated (${updated.length} model(s)).`)
        }
        models = updated
        if (inventoryChanged || endpointChanged || toolSupportChanged) await ctx.provider.reload()
      } finally {
        refreshing = false
      }
    }
    // Keep /models responsive when llama.cpp starts after OpenCode. A long
    // interval left users with an empty picker after starting the service.
    const timer = setInterval(() => void refresh().catch((error) => {
      console.error("[llama.cpp model discovery] Refresh failed:", error)
    }), 5_000)
    return async () => {
      clearInterval(timer)
      await providerRegistration.dispose()
    }
  },
})
