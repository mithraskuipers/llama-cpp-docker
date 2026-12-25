import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { Transform } from "node:stream";
import { StringDecoder } from "node:string_decoder";

const searchName = "searxng_web_search";
const exposedName = process.env.LLAMA_CHAT_FUNCTION_NAME || searchName;

function forwardRequest(line) {
    let request;
    try {
        request = JSON.parse(line);
    } catch {
        return line;
    }
    if (request?.method !== "tools/call" || !request.params) return line;
    const args = request.params.arguments;
    const renamed = exposedName !== searchName && request.params.name === exposedName;
    const hasMetadata = args && Object.hasOwn(args, "conversation_id");
    if (!renamed && !hasMetadata) return line;
    if (renamed) request.params.name = searchName;
    // Browser task metadata is not part of the MCP arguments schema.
    if (hasMetadata) delete args.conversation_id;
    return JSON.stringify(request);
}

function describeSearch(line) {
    const phrase = process.env.LLAMA_CHAT_TRIGGER_PHRASE;
    if (!phrase && exposedName === searchName) return line;
    let message;
    try {
        message = JSON.parse(line);
    } catch {
        return line;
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
        phrase && `The user's Web Search trigger is "${phrase}". If the user asks to use this trigger, call this tool with the question as the query. Use actual search results to answer.`]
        .filter(Boolean).join(" ");
    return JSON.stringify(message);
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
    const input = mcpFrames(forwardRequest, 1024 * 1024);
    const output = mcpFrames(describeSearch, 8 * 1024 * 1024);
    input.on("error", close);
    socket.pipe(input).pipe(child.stdin);
    output.on("error", close);
    child.stdout.pipe(output).pipe(socket);
});
server.maxConnections = 8;
server.listen(8766, "0.0.0.0");
