import { spawn } from "node:child_process";
import { createServer } from "node:net";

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
    socket.pipe(child.stdin);
    child.stdout.pipe(socket);
});
server.maxConnections = 8;
server.listen(8766, "0.0.0.0");
