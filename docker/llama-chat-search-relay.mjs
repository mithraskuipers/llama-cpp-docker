import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { Transform } from "node:stream";
import { StringDecoder } from "node:string_decoder";

const searchName = "searxng_web_search";
const exposedName = process.env.LLAMA_CHAT_FUNCTION_NAME || searchName;
const maxSources = 6;

function forwardRequest(line, searches) {
    let request;
    try {
        request = JSON.parse(line);
    } catch {
        return line;
    }
    if (request?.method !== "tools/call" || !request.params) return line;
    const args = request.params.arguments ??= {};
    if (typeof args !== "object" || Array.isArray(args)) return line;
    // Browser task metadata is not part of the MCP arguments schema.
    delete args.conversation_id;
    delete args.resp_type;
    if (request.params.name === exposedName) {
        searches.add(request.id);
        request.params.name = searchName;
        // Request the actual result rows and retain engine diagnostics.
        args.response_format = "json";
        args.result_detail = "full";
        args.num_results = Math.min(maxSources, args.num_results ?? maxSources);
    }
    return JSON.stringify(request);
}

function describeSearch(line, searches) {
    const phrase = process.env.LLAMA_CHAT_TRIGGER_PHRASE;
    let message;
    try {
        message = JSON.parse(line);
    } catch {
        return line;
    }
    if (searches.delete(message?.id)) {
        if (message.result && !message.result.isError) message.result = formatSearchResults(message.result);
        return JSON.stringify(message);
    }
    const tools = message?.result?.tools;
    if (!Array.isArray(tools)) return line;
    const search = tools.find(tool => tool?.name === searchName);
    if (!search) return line;
    if (exposedName !== searchName && tools.some(tool => tool?.name === exposedName)) {
        console.error("The configured Web Search name conflicts with another connector function.");
        message.result.tools = tools.filter(tool => tool?.name !== exposedName);
        return JSON.stringify(message);
    }
    search.name = exposedName;
    search.description = [search.description,
        phrase && `The user's Web Search trigger is "${phrase}". If the user asks to use this trigger, call this tool with the question as the query.`,
        "Use the returned titles, snippets and URLs as evidence. Cite the URLs, and report when no usable sources were returned."]
        .filter(Boolean).join(" ");
    return JSON.stringify(message);
}

function formatSearchResults(result) {
    let data = result.structuredContent?.data;
    // llama.cpp consumes MCP text parts, and some connector builds only put
    // the SearXNG rows in a JSON text part.
    if (!Array.isArray(data?.results)) {
        for (const part of result.content ?? []) {
            if (part.type !== "text") continue;
            try {
                const parsed = JSON.parse(part.text);
                if (Array.isArray(parsed?.results)) {
                    data = parsed;
                    break;
                }
            } catch {
                // Other text parts can contain connector diagnostics.
            }
        }
    }
    const text = (value, limit) => typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, limit) : "";
    const sources = new Map();
    for (const row of Array.isArray(data?.results) ? data.results : []) {
        const url = typeof row?.url === "string" ? row.url.trim() : "";
        if (url.length > 2048 || !/^https?:\/\/[^\s]+$/i.test(url) || !URL.canParse(url) || sources.has(url)) continue;
        const title = text(row?.title, 180);
        const snippet = text(row?.content, 420);
        if (!title && !snippet) continue;
        sources.set(url, {title, snippet});
        if (sources.size === maxSources) break;
    }
    const engines = data?.unresponsive_engines;
    const engineNames = Array.isArray(engines)
        ? engines.slice(0, 5).map(engine => text(Array.isArray(engine) ? engine[0] : engine, 60)).filter(Boolean)
        : [];
    if (!sources.size) {
        const reason = Array.isArray(data?.results) ? "SearXNG returned no usable sources." : "SearXNG did not return readable search results.";
        const detail = engineNames.length ? " Unresponsive engines: " + engineNames.join(", ") + "." : "";
        return {isError: true, content: [{type: "text", text: reason + detail}]};
    }
    const lines = [...sources].map(([url, {title, snippet}], index) =>
        [`[${index + 1}] ${title || url}`, `URL: ${url}`, snippet && `Snippet: ${snippet}`].filter(Boolean).join("\n"));
    return {...result, content: [{type: "text", text: `Web Search sources (${sources.size})\n\n` + lines.join("\n\n")}]};
}

function mcpFrames(rewrite, limit) {
    const decoder = new StringDecoder("utf8");
    let pending = "";
    return new Transform({
        transform(chunk, _encoding, done) {
            const lines = (pending + decoder.write(chunk)).split("\n");
            pending = lines.pop();
            if (pending.length > limit || lines.some(line => line.length > limit)) {
                return done(new Error("MCP request exceeds the relay frame limit."));
            }
            for (const line of lines) this.push(rewrite(line) + "\n");
            done();
        },
        flush(done) {
            pending += decoder.end();
            if (pending) this.push(rewrite(pending) + "\n");
            done();
        },
    });
}


const [command, ...args] = process.argv.slice(2);
const server = createServer(socket => {
    const child = spawn(command, args, { stdio: ["pipe", "pipe", "inherit"] });
    const close = () => {
        child.kill();
        socket.destroy();
    };
    const deadline = setTimeout(close, 120_000);
    socket.setTimeout(120_000, close);
    socket.on("error", close);
    socket.on("close", () => { clearTimeout(deadline); child.kill(); });
    child.stdin.on("error", close);
    child.on("error", close);
    const searches = new Set();
    const input = mcpFrames(line => forwardRequest(line, searches), 1024 * 1024);
    const output = mcpFrames(line => describeSearch(line, searches), 8 * 1024 * 1024);
    input.on("error", close);
    socket.pipe(input).pipe(child.stdin);
    output.on("error", close);
    child.stdout.pipe(output).pipe(socket);
});
server.maxConnections = 8;
server.listen(8766, "0.0.0.0");
