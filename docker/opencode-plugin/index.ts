import { Model, Plugin, Provider } from "@opencode/plugin"
import { readFile } from "node:fs/promises"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

type Settings = { baseURL: string; context: number; routerMode: boolean; wslHost?: boolean; networkMode?: string }
type LlamaModel = {
  id?: string
  name?: string
  context_length?: number
  status?: { value?: string; args?: string[] }
  architecture?: { input_modalities?: string[] }
  capabilities?: { tools?: boolean }
  chat_template_tool_use?: unknown
}
type LlamaProps = {
  role?: string
  default_generation_settings?: { n_ctx?: number }
  chat_template_tool_use?: unknown
  ui_settings?: { llamaCppManager?: { context?: number; parallel?: number } }
}
let lastDiscoveryError = ""
let lastDiscoveryResult = ""

// Keep the chat API key out of the generated OpenCode profile files.
const apiKey = process.env.LLAMA_CPP_API_KEY?.trim()
const authHeaders = apiKey ? { Authorization: `Bearer ${apiKey}` } : undefined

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
      const response = await fetch(`${baseURL}/health`, { signal: controller.signal, headers: authHeaders, redirect: "error" })
      if (!response.ok) continue
      const endpoints = settings.routerMode ? ["/models", "/v1/models"] : ["/v1/models", "/models"]
      for (const endpoint of endpoints) {
        try {
          const inventory = await fetch(`${baseURL}${endpoint}`, { signal: controller.signal, headers: authHeaders, redirect: "error" })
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

function modelLimits(rawContext: number) {
  const context = Math.floor(rawContext)
  // Prompt and completion share the same llama.cpp context window.
  const output = Math.min(4096, Math.floor(context / 4))
  return { context, input: context - output, output }
}

function validContext(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 512
}

function positiveArg(args: unknown, ...flags: string[]): number | undefined {
  if (!Array.isArray(args)) return undefined
  for (let i = args.length - 1; i >= 0; i--) {
    const arg = args[i]
    if (typeof arg !== "string") continue
    const [flag, inline] = arg.split("=", 2)
    if (!flags.includes(flag)) continue
    const value = Number(inline ?? args[i + 1])
    return Number.isSafeInteger(value) && value > 0 ? value : undefined
  }
}

function contextForModel(row: LlamaModel, props: LlamaProps | null, root: LlamaProps | null, fallback: number): number {
  const measured = props?.default_generation_settings?.n_ctx
  if (validContext(measured)) return measured

  const configured = root?.ui_settings?.llamaCppManager
  const total = positiveArg(row.status?.args, "--ctx-size", "-c") ?? configured?.context
  const slots = positiveArg(row.status?.args, "--parallel", "-np") ?? configured?.parallel
  // The saved OpenCode value is only a fallback for older services. An
  // unloaded model's context_length can be its training limit, not a budget.
  const estimated = validContext(total)
    ? Math.max(512, Math.floor(total / (slots && slots > 0 ? slots : 1)))
    : fallback
  const perSlotCap = positiveArg(row.status?.args, "--kv-unified-per-slot")
  return Math.min(estimated, perSlotCap ?? estimated, validContext(row.context_length) ? row.context_length : estimated)
}

async function requestProps(baseURL: string, signal: AbortSignal, model?: string): Promise<LlamaProps | null> {
  // Probing metadata must never load an idle model or evict the active one.
  const query = model ? "?" + new URLSearchParams({ model, autoload: "false" }) : ""
  try {
    const response = await fetch(`${baseURL}/props${query}`, { signal, headers: authHeaders, redirect: "error" })
    return response.ok ? await response.json() as LlamaProps : null
  } catch {
    return null
  }
}

async function requestModels(settings: Settings) {
  const { baseURL, context } = settings
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 4000)
  try {
    const rootProps = await requestProps(baseURL, controller.signal)
    const router = rootProps?.role === "router" ||
      (!validContext(rootProps?.default_generation_settings?.n_ctx) && settings.routerMode)
    let response: Response
    let payload: any
    let rows: LlamaModel[]
    if (router) {
      response = await fetch(`${baseURL}/models`, { signal: controller.signal, headers: authHeaders, redirect: "error" })
      payload = response.ok ? await response.json() : null
      rows = Array.isArray(payload?.data) ? payload.data : []
    } else rows = []
    if (!router || rows.length === 0) {
      response = await fetch(`${baseURL}/v1/models`, { signal: controller.signal, headers: authHeaders, redirect: "error" })
      if (!response.ok) return null
      payload = await response.json()
      rows = Array.isArray(payload?.data) ? payload.data : []
    }
    const providerID = Provider.ID.make("llama-cpp")
    const models = new Map<string, ReturnType<typeof Model.Info.default>>()
    await Promise.all(rows.map(async (row) => {
      if (typeof row?.id !== "string" || row.id.length === 0) return
      const id = row.id
      const base = Model.Info.default(providerID, Model.ID.make(id))
      const modalities = row.architecture?.input_modalities
      const input: Array<"text" | "image"> = Array.isArray(modalities) && modalities.includes("image") ? ["text", "image"] : ["text"]
      const props = router
        ? row.status?.value === "loaded" ? await requestProps(baseURL, controller.signal, id) : null
        : rootProps
      const contextLimit = contextForModel(row, props, rootProps, context)
      const tools = typeof row.capabilities?.tools === "boolean"
        ? row.capabilities.tools
        : hasToolUseTemplate(row.chat_template_tool_use) || hasToolUseTemplate(props?.chat_template_tool_use)
      models.set(id, {
        ...base,
        name: typeof row.name === "string" && row.name ? row.name : id,
        limit: { ...base.limit, ...modelLimits(contextLimit) },
        capabilities: { ...base.capabilities, tools, input, output: ["text"] },
      })
    }))
    lastDiscoveryError = ""
    const result = rows.length === 0 ? "connected-empty" : `connected-${models.size}`
    if (result !== lastDiscoveryResult) {
      console.info(rows.length === 0
        ? `[llama.cpp model discovery] Connected to ${baseURL}, but the server reported no models. Start llama.cpp with a model loaded.`
        : `[llama.cpp model discovery] Found ${models.size} model(s) at ${baseURL}.`)
      lastDiscoveryResult = result
    }
    return [...models.values()].sort((a, b) => a.id.localeCompare(b.id))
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
    let settings = await readSettings()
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
          settings: { baseURL: `${settings.baseURL}/v1`, ...(apiKey ? { apiKey } : {}) },
        },
        models,
      })
    })
    // Apply the server-derived budget to discovered llama.cpp models in the
    // final model registry, too. Old static limits can outlive a provider update.
    const modelRegistration = await ctx.model.transform((editor) => {
      for (const model of models) {
        if (!editor.get(providerID, model.id)) continue
        editor.update(providerID, model.id, (draft) => {
          draft.limit = { ...draft.limit, ...model.limit }
        })
      }
    })

    let refreshing = false
    const refresh = async () => {
      if (refreshing) return
      refreshing = true
      try {
        // WSL NAT can assign a different Windows-host gateway after networking
        // restarts. Resolve it for every inventory refresh, not just at startup.
        const activeSettings = await readSettings()
        if (activeSettings.wslHost) activeSettings.baseURL = await currentWslHost(activeSettings)
        const updated = await requestModels(activeSettings)
        if (updated === null) return
        const endpointChanged = settings.baseURL !== activeSettings.baseURL
        const inventoryChanged = JSON.stringify(updated) !== JSON.stringify(models)
        if (endpointChanged) console.info(`[llama.cpp model discovery] WSL route changed; using ${activeSettings.baseURL}.`)
        if (inventoryChanged || endpointChanged) {
          const previousSettings = settings
          const previousModels = models
          settings = activeSettings
          models = updated
          try {
            await ctx.provider.reload()
          } catch (error) {
            settings = previousSettings
            models = previousModels
            throw error
          }
          if (inventoryChanged) console.info(`[llama.cpp model discovery] Model list or context limits updated (${models.length} model(s)).`)
        }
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
      await modelRegistration.dispose()
      await providerRegistration.dispose()
    }
  },
})
