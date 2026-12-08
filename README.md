# llama.cpp with Docker

Run the same `llama-server` project on Windows (Docker Desktop with Linux containers) or Linux (Docker Engine), without installing build tools on the host. Tool-downloaded models and your own local model files stay organized under `models/` beside this project.

## Repository layout

- `docker/`: Dockerfile and CPU/CUDA Compose configurations.
- `app/`: shared cross-platform Python manager and interactive terminal dashboard.
- `docker/launcher.sh`: container entrypoint.
- `start.bat`, `start.sh`, `stop.bat`, and `stop.sh`: small Windows and Linux launchers, kept at the project root for easy access. They start the shared Python manager and handle its private `.venv` automatically.
- `.env.example`: starting point for local settings; the launcher creates `.env` beside the project files.
- `.image-mode`: saved choice between the upstream prebuilt image and a local source build.
- `models/downloaded/`: models downloaded by llama.cpp through the tool.
- `models/manual/`: local GGUF files you add yourself. GGUF files directly in `models/` are also recognized for compatibility with existing installs.
- `cache/`: legacy download location. Existing downloads are moved into `models/downloaded/` the next time the service starts; conflicting legacy files are left untouched as a safety copy.

## Requirements

- Python 3.10 or later. The launch scripts create and use a project-local `.venv` automatically; users do not activate it manually. The terminal interface and its dependencies are installed into that private environment on first launch.
- Docker Desktop for Windows with WSL 2 / Linux containers, or Docker Engine on Linux.
- Docker Compose v2 (`docker compose`, not legacy `docker-compose`).
- Internet access for the first image build or prebuilt image download, and Hugging Face downloads.
- Several GB of free disk space for the build and model. RAM/VRAM needs depend on the chosen model.
- Optional NVIDIA CUDA: supported NVIDIA driver, Linux GPU container support on Linux (NVIDIA Container Toolkit), or Docker Desktop WSL 2 GPU support on Windows. The source-built CUDA image uses CUDA 12.6 runtime libraries; prebuilt mode uses the upstream image's CUDA runtime. CPU mode works without NVIDIA.

## Main menu and setup

1. Extract the folder somewhere with adequate disk space.
2. Double-click `start.bat` on Windows, or run `./start.sh` on Linux. If needed, run `chmod +x start.sh stop.sh delete-all.sh` first. Both launchers use the same dark, interactive terminal dashboard. Navigate between actions with Tab, activate one with Enter, press R to refresh status, and Q to quit. Smaller terminals can scroll through the dashboard. The Web Search manager stays in the dashboard and displays setup output in its activity panel. Other detailed setup tasks open in a focused terminal view and return to the dashboard when complete.
3. Before checking or installing `.venv` dependencies, a Git checkout checks its configured `origin` for newer project commits. If updates are available, it shows the number of commits and latest change, then asks before updating. An update is applied only when it can safely fast-forward without overwriting local changes; the launcher restarts with the updated files. Choosing No, a network failure, or a ZIP download continues with the current version. ZIP downloads show the project page for manual updates.
4. **SERVICE AND ACCESS** contains **1. Start service / show its address**, **2. Stop service**, **3. Restart service**, and **4. Show status and connection instructions**. Restart reboots the existing container in place, keeping its configuration and persistent model files. If the container is stopped, choose 1 to start it. The launcher reuses the installed container and image, waits for health, then shows the address. Stop preserves the container, installation, and model files so the next start does not need a rebuild.
5. **INSTALLATION** contains **5. Install or reinstall llama.cpp** and **6. Uninstall llama.cpp**. Install builds or downloads the selected image only. It does not choose or download a model and does not start the service. Uninstall removes the service container and project images after confirmation, while keeping `.env` and all files under `models/`.
6. On installation, the launcher creates `.env` and prints GPU and Docker GPU status. If Docker cannot use the GPU, it shows setup instructions and asks before continuing with CPU. The numbered image menu marks each image as installed or needing a download/build. You can choose either method again; the saved choice only sets the default. The image build can take several minutes for source mode; prebuilt mode downloads the upstream image and builds the small local launcher layer.
7. When ready to use a model, choose **7. Add or switch model** or **1. Start service**. Select a suggested model, reuse the configured model, enter another Hugging Face model, or select a local GGUF. Suggestions include `mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF:Q4_K_M` (text, about 1.2 GB) and `noctrex/Huihui-Qwen3-VL-8B-Instruct-abliterated-GGUF:Q4_K_M` (image and text, about 5.8 GB including the vision projector). The 1.5B model is small for basic chat and is not recommended for OpenCode coding-agent tasks or reliable tool use. The 8B Qwen3 model is the stronger of these suggestions for OpenCode. The manager marks cached downloads. Model downloads are optional and start only after choosing a model. Sizes depend on model and quantization.
8. After you select a model, the launcher starts the installed image and waits for the server health check to confirm the model is loaded. It shows elapsed-time updates and recent llama-server activity. On success, a separate green ready panel shows the address, backend, and next steps. If startup fails or times out, it shows container status and recent logs.
9. Open the address shown in the ready panel. Downloaded models are kept in `models/downloaded/`; local GGUF files you provide belong in `models/manual/`. Existing downloads from older installs are moved from `cache/` when the service next starts. Stop the service before removing model files if you want to reclaim disk space.

The **MODELS** section in the main menu contains **Add or switch model**. For Hugging Face repositories, the manager lists standalone GGUF files and their sizes so you can select the desired parameter/quantization variant before downloading. It excludes patch-only folders such as `Maya`, and explains when a repository contains no directly loadable GGUF. A token saved through the manager is passed to llama.cpp as `HF_TOKEN` for authenticated model downloads. The startup screen shows exact download bytes when the running llama.cpp build reports them. The normal service serves one selected model at a time, while previous tool downloads remain under `models/downloaded/` for later switches. **MODEL CACHE** lists and removes tool-downloaded files; files you added under `models/manual/` are shown separately and are never deleted by that menu.

The **OPENCODE** section lists Windows and each registered WSL distribution separately on Windows, or the current Linux profile. Select one detected environment, then configure/update or undo the llama.cpp connection for that environment. Each WSL distribution has its own Linux home and OpenCode configuration. During setup, choose current-model mode for the normal single-model service or router mode to expose all models in llama.cpp's cache and `models/manual/`; llama.cpp loads models on demand and keeps at most one loaded by default. Router mode changes the shared service configuration and requires a restart. OpenCode must also be restarted after installing or removing the plugin. You can save the connection before starting llama.cpp; downloaded or local GGUF models appear in OpenCode after the service starts. **Add or switch model** now downloads Hugging Face models through the router API while keeping router mode enabled, with byte progress and pause support. Existing local GGUFs are already available to the router. The server uses each GGUF's Jinja chat template, and OpenCode tools are advertised only when llama.cpp reports a dedicated tool-use template. Models without one remain available for chat without tool definitions. Larger instruction models tend to follow OpenCode's agent prompts more reliably. The app removes only plugin files whose saved hashes still match, then restores its prior router settings only when they have not been changed since setup.

The **WEB SEARCH** section installs an optional SearXNG Docker service and connects it to OpenCode through the `mcp-searxng` MCP server. Windows setup requires the OpenCode CLI (`opencode.exe`) on `PATH`; finding an OpenCode config folder alone is not enough to register the MCP server. Install the Windows CLI by running `curl -fsSL https://opencode.ai/v2/install | bash` from Command Prompt or PowerShell when Git Bash is available on `PATH`, or run it in Git Bash. Do not run this command in WSL when configuring Windows OpenCode, because that installs the Linux CLI in WSL. After installation, reopen the manager and choose **Configure or update web search**. On Windows, select Windows OpenCode or a specific WSL distribution with Docker access. Linux configures the current OpenCode profile. SearXNG is published only on the local loopback address, and the MCP container reaches it over a private Docker network. Setup adds a `/llama-search` command for explicit searches. Undo restores the prior global OpenCode configuration only if it has not changed since setup; SearXNG data stays under the ignored `.data/searxng/` directory. Search terms are sent to upstream search engines through SearXNG, and reading result pages contacts those sites directly, so avoid putting credentials or private details in search queries.

The **HUGGING FACE** section lets you save, replace, or remove a token. Token input is hidden, the value is stored in `.env`, and `.env` plus `.env.*` are ignored by Git (`.env.example` remains tracked). Do not commit or share your `.env` file.

The **LOCAL RAG** section turns a folder of notes, docs, or source files into a private, searchable index that OpenCode can query. From the dashboard's **LOCAL RAG** group (or text-menu option 13) you can select a source folder, set up the dedicated `.rag-venv` (installing PyTorch — CPU or CUDA — plus the embedding, vector, and search packages), scan and preview files, build or update the ChromaDB + BM25 index, run hybrid searches, view statistics, back up/restore the index, delete it, and connect it to OpenCode. Indexing runs fully on your machine with the default `BAAI/bge-small-en-v1.5` embedding model; nothing leaves the computer. Once ingested, choose **Connect index to OpenCode** to register the `localrag` MCP server in Windows or a WSL OpenCode config, then run `/mcps` in OpenCode and ask questions such as "search my notes for <topic>". Generated data lives under the ignored `.rag/` config and `rag-workspace/` folders; your source files are never modified.

While a model downloads or loads, the startup screen shows byte-based progress when the llama.cpp progress API reports it, including downloaded and total size. During model loading it shows the reported stage and percentage. If the running llama.cpp build does not expose progress details, the screen says so instead of displaying a misleading percentage.

The **CONFIGURATION** section reports detected system RAM and NVIDIA GPU memory, recommends a cautious context size, and offers numbered presets from 4,096 to 65,536 tokens plus a custom value. These recommendations are estimates because the model, GPU offload, and other applications affect memory use. It also lets you enable or disable llama.cpp context shifting. Context shifting can discard older tokens during generation, but it does not enlarge the context or preserve discarded text. It does not reliably shorten oversized OpenCode conversation requests; use OpenCode's own compaction for long coding sessions. Settings are saved in `.env`; changing them restarts a running service if you choose to apply them immediately. Type `Q` in the manager menu to quit cleanly.

## Remove the project setup

Run `delete-all.bat` on Windows or `./delete-all.sh` on Linux. The script asks you to type `DELETE`, then removes this project's llama.cpp and SearXNG containers, the project's Docker images and private network, generated SearXNG files, `.env`, the Python virtual environment, and app-managed OpenCode setup in Windows and registered WSL profiles. It restores backed-up OpenCode settings when their ownership checks still match. Unrelated Docker resources and customized OpenCode files are left untouched. Model files under `models/` are kept unless you separately confirm their deletion. The project source and Git history remain so the cleanup script can be run again.

Starting with no arguments opens the service and installation manager. Passing flags skips that menu and installs the image only: use `start.bat --cpu` or `./start.sh --cpu` to force CPU, `--cuda` to require CUDA, and `--prebuilt` or `--source` to choose the image method. Select a model later with menu option 7 or start the service with option 1. CUDA-required mode exits with setup guidance instead of falling back if GPU support is unavailable.

At launch, choose one of three access modes: **UI based** keeps you in the terminal manager, **Web based** opens the browser version of this manager on this computer, and **Web based + network availability** binds the manager dashboard to the LAN so other devices can use it. The selected mode is saved in `.env` as `LLAMA_FRONTEND` and `LLAMA_BIND`; the dashboard also links to llama.cpp's chat page and API.

For non-interactive use, set `LLAMA_MODEL` in `.env` or in the environment. For a local file, use `models/manual/name.gguf` after placing it in `models/manual/`. For gated Hugging Face repositories, set `HF_TOKEN` in `.env`. To avoid a download, choose the defer option; the launcher exits without starting the server and asks again next time.

## NVIDIA CUDA

- Windows manager + Docker Desktop (including when OpenCode runs in WSL Kali): install the [NVIDIA display driver on Windows](https://www.nvidia.com/drivers/), update WSL with `wsl --update`, and enable Docker Desktop's WSL 2 engine with Linux containers. Restart WSL and Docker Desktop after changes. The manager checks `nvidia-smi` on Windows and tests Docker's `--gpus all` access before a CUDA build; its first check may download an NVIDIA test image. CUDA runtime libraries come from the container image. You do not need to install a CUDA Toolkit or Linux NVIDIA driver in Kali just to run OpenCode as a client. See NVIDIA's [CUDA on WSL guide](https://docs.nvidia.com/cuda/wsl-user-guide/index.html) and Docker's [GPU support guide](https://docs.docker.com/desktop/features/gpu/).
- Linux: automatic detection is the default. Install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html); `docker run --rm --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi` must work. You can also require GPU mode with `./start.sh --cuda`.

CUDA startup checks the host driver and Docker GPU pass-through before building or starting the application. The prebuilt CUDA image is checked against its CUDA 12.8.1 driver requirement. CUDA is opt-in. NVIDIA is the only GPU backend configured here; AMD/Intel Vulkan is not claimed.

The source-built images use the `LLAMA_CPP_REF` setting. Prebuilt mode uses the official `ghcr.io/ggml-org/llama.cpp:server` or `server-cuda` image and does not compile llama.cpp locally. The first prebuilt start downloads that image; only the small project launcher layer is built. Upstream prebuilt tags track upstream releases, and upstream notes that CUDA images are built but receive limited CI testing.

## Use the running server

- Start with `start.bat` on Windows or `./start.sh` on Linux. The main menu shows whether the service is running or stopped. Choose **1. Start service / show its address** to start a stopped container without rebuilding, **3. Restart service** to gracefully restart it, or **4. Show status and connection instructions** to display connection details.
- The default published port is `8080`. If it is occupied, the launcher checks the next ports, retries Docker bind conflicts, and saves the first available port in `.env` as `LLAMA_PORT`. You can still set `LLAMA_PORT` to choose a preferred port. The startup panel reports the actual host-to-container mapping.
- SearXNG uses `8888` by default. Its setup applies the same fallback and saves the selected port as `SEARXNG_PORT` in `.env`. These saved assignments are coordinated so the services do not claim each other's ports. OpenCode and the dashboard use the ports actually published by Docker.
- Open the address shown in the startup panel in a browser on the machine running Docker. The `/health` endpoint reports readiness, and `/v1/models` lists the loaded model. The OpenAI-compatible chat endpoint is `/v1/chat/completions`; the API base URL is the shown address plus `/v1`.
- The browser manager runs on its own port (default `8765`) so it does not conflict with llama.cpp. Its dashboard links to the llama.cpp chat page at the service port (for example `http://localhost:8080/`). Use the network-accessible launch mode only on a trusted LAN and allow the manager port through Windows Firewall if required.
- When Docker runs on Windows and a client runs inside WSL 2, mirrored networking supports `localhost`. With default NAT networking, get the Windows host IP from WSL with `ip route show | awk '/default/ {print $3; exit}'`, then use `http://<Windows-host-IP>:<port>` as the server address, replacing `<port>` with the port shown by the launcher. The launcher prints a copyable health-check command and API base URL for this case. See Microsoft's [WSL networking guidance](https://learn.microsoft.com/en-us/windows/wsl/networking).
- The server port is published through Docker's host networking. Windows Firewall or VPN rules can affect WSL access. Docker documents port forwarding in its [networking guide](https://docs.docker.com/desktop/features/networking).
- Follow logs with `docker logs -f llama-cpp`. Stop the service from the main menu or with `stop.bat` on Windows or `./stop.sh` on Linux/WSL. These stop actions preserve the container and installation so the main menu can start it again.

Example request from WSL or Linux after choosing the correct base address and port:

```bash
PORT=8080 # Replace with the port shown by the launcher.
curl "http://localhost:${PORT}/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Hello"}],"max_tokens":64}'
```

## Stop, logs, settings

- Windows: `stop.bat`; Linux: `./stop.sh`. The launcher records the selected backend so stop uses the matching Compose configuration. You may pass `--cuda` to the stop script to override that record.
- Logs: `docker compose -f docker/docker-compose.yml logs -f llama`; for CUDA use `docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml logs -f llama`.
- Settings in `.env`: `LLAMA_PORT` (8080), `LLAMA_BIND` (local or network binding), `LLAMA_MANAGER_PORT` (8765), `LLAMA_CTX` (8192), `LLAMA_CONTEXT_SHIFT` (false), `LLAMA_MODEL`, `LLAMA_ARG_HF_FILE` (selected GGUF file within a Hugging Face repository), `HF_TOKEN`, `LLAMA_NGL` (GPU layers), and `LLAMA_CPP_REF`.
- Model files and llama.cpp downloads persist under `models/`.
- During startup, press **X** to cancel model downloading and stop the container cleanly. Downloaded parts stay in `models/downloaded/` and can resume next time.
- `docker compose -f docker/docker-compose.yml down` stops the CPU service without deleting model files under `models/`. Include both compose files as above for CUDA. `--rmi local` also removes the built image.

## GPU/model notes

The source-built CUDA profile builds llama.cpp with `GGML_CUDA=ON` and uses NVIDIA CUDA 12.6 container libraries. The prebuilt CUDA profile uses the upstream CUDA-enabled server image. Both request all GPUs through Compose `gpus: all`. The CPU source profile compiles a CPU build. Driver compatibility and available VRAM depend on the host; scripts verify the container sees the NVIDIA GPU but cannot guarantee a particular model fits. CUDA defaults to 99 GPU layers, CPU to 0; set `LLAMA_NGL` in `.env` to adjust.

The image build clones `LLAMA_CPP_REF` (default `master`) from the official llama.cpp repository. For repeatable builds, set this to a release tag or commit before building.
