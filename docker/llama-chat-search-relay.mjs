import { spawn } from "node:child_process";
import { createServer } from "node:net";
import { Transform } from "node:stream";
import { StringDecoder } from "node:string_decoder";

function stripConversationMetadata(line) {
    let request;
    try {
        request = JSON.parse(line);
    } catch {
        return line;
    }
    const args = request?.params?.arguments;
    // Some llama-server builds attach browser conversation metadata for server tasks.
    // It is not part of an MCP search tool's argument schema.
    if (request?.method !== "tools/call" || !args || !Object.hasOwn(args, "conversation_id")) return line;
    delete args.conversation_id;
    return JSON.stringify(request);
}

function searchInput() {
    const decoder = new StringDecoder("utf8");
    let pending = "";
    return new Transform({
        transform(chunk, _encoding, done) {
            const lines = (pending + decoder.write(chunk)).split("\n");
            pending = lines.pop();
            if (pending.length > 1024 * 1024 || lines.some(line => line.length > 1024 * 1024)) {
                return done(new Error("MCP request exceeds the relay frame limit."));
            }
            for (const line of lines) this.push(stripConversationMetadata(line) + "\n");
            done();
        },
        flush(done) {
            pending += decoder.end();
            if (pending) this.push(stripConversationMetadata(pending) + "\n");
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
    const input = searchInput();
    input.on("error", close);
    socket.pipe(input).pipe(child.stdin);
    child.stdout.pipe(socket);
});
server.maxConnections = 8;
server.listen(8766, "0.0.0.0");
