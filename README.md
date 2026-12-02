# llama.cpp with Docker

Run the same `llama-server` project on Windows (Docker Desktop with Linux containers) or Linux (Docker Engine), without installing build tools on the host. Models and Hugging Face downloads stay in `models/` and `cache/` beside this project.

## Repository layout

- `docker/`: Dockerfile and CPU/CUDA Compose configurations.
- `docker/launcher.sh`: container entrypoint.
- `start.bat`, `start.sh`, `stop.bat`, and `stop.sh`: Windows and Linux launchers, kept at the project root for easy access.
- `.env.example`: starting point for local settings; the launcher creates `.env` beside the project files.
- `.image-mode`: saved choice between the upstream prebuilt image and a local source build.
- `models/` and `cache/`: persistent model and download data, created on first start.

## Requirements

- Docker Desktop for Windows with WSL 2 / Linux containers, or Docker Engine on Linux.
- Docker Compose v2 (`docker compose`, not legacy `docker-compose`).
- Internet access for the first image build or prebuilt image download, and Hugging Face downloads.
- Several GB of free disk space for the build and model. RAM/VRAM needs depend on the chosen model.
- Optional NVIDIA CUDA: supported NVIDIA driver, Linux GPU container support on Linux (NVIDIA Container Toolkit), or Docker Desktop WSL 2 GPU support on Windows. The source-built CUDA image uses CUDA 12.6 runtime libraries; prebuilt mode uses the upstream image's CUDA runtime. CPU mode works without NVIDIA.

## Main menu and setup

1. Extract the folder somewhere with adequate disk space.
2. Double-click `start.bat` on Windows, or run `./start.sh` on Linux. If needed, run `chmod +x start.sh stop.sh` first. The launcher opens the same numbered manager menu on both platforms.
3. **SERVICE AND ACCESS** contains **Start service / show its address**, **Stop service**, and **Show status and connection instructions**. If the container is stopped, choose 1 to start it. The launcher reuses the installed container and image, waits for health, then shows the address. Stop preserves the container, installation, model, and cache so the next start does not need a rebuild.
4. **INSTALLATION** contains **Install or reinstall llama.cpp** and **Uninstall llama.cpp**. Reinstall opens the GPU and image choices. Uninstall removes the service container and project images after confirmation, while keeping `.env`, models, and cache.
5. On first installation, the launcher creates `.env` and persistent folders, then prints GPU and Docker GPU status. If Docker cannot use the GPU, it shows setup instructions and asks before continuing with CPU. The numbered image menu marks each image as installed or needing a download/build. You can choose either method again; the saved choice only sets the default.
6. Choose whether to use the configured model, enter another Hugging Face model, select a local GGUF, or defer model setup. For new users, the suggested starter is `mradermacher/DeepSeek-R1-Distill-Qwen-1.5B-abliterated-GGUF`; llama.cpp selects its Q4_K_M quantization by default (about 1.2 GB). You can enter any other Hugging Face repo or choose a local GGUF instead. The launcher marks a cached model and defaults to deferring when it would need to download model files. Downloads can take time and disk space; the exact size depends on the selected model and quantization. Deferring exits before the server image is built or started.
7. After choosing a model, the launcher builds and starts the selected image. The initial source build can take several minutes; prebuilt mode downloads the upstream image on first use and builds only the small local launcher layer.
8. The launcher waits until the server health check confirms the model is loaded before printing `Ready`. It shows concise elapsed-time updates and recent llama-server activity as it appears. On success, a separate green ready panel shows the address, backend, and next steps. If startup fails or times out, it shows the container status and recent logs and leaves the window open for inspection.
9. Open the address shown in the ready panel. Model files are stored in `cache/` or `models/` and are reused on later starts. Stop the service before removing cached files if you want to reclaim disk space.

The **MODELS** section in the main menu contains **Add or switch model**. For Hugging Face repositories, the manager lists standalone GGUF files and their sizes so you can select the desired parameter/quantization variant before downloading. It excludes patch-only folders such as `Maya`, and explains when a repository contains no directly loadable GGUF. The service serves one selected model at a time, while previously downloaded models remain in `cache/` for later switches. **MODEL CACHE** lists cached downloads and lets you remove selected entries after stopping the service.

The **HUGGING FACE** section lets you save, replace, or remove a token. Token input is hidden, the value is stored in `.env`, and `.env` plus `.env.*` are ignored by Git (`.env.example` remains tracked). Do not commit or share your `.env` file.

While a model downloads or loads, the startup screen shows a progress indicator. It displays a percentage when the server reports one; otherwise it clearly labels the indicator as an activity animation rather than an exact byte count.

The **CONFIGURATION** section lets you set the context window size and enable or disable llama.cpp context shifting. Context shifting can discard older tokens during generation, but it does not enlarge the context or preserve discarded text. It does not reliably shorten oversized OpenCode conversation requests; use OpenCode's own compaction for long coding sessions. Settings are saved in `.env`; changing them restarts a running service if you choose to apply them immediately.

Starting with no arguments opens the service and installation manager. Passing flags skips that menu and goes directly to install or reinstall: use `start.bat --cpu` or `./start.sh --cpu` to force CPU, `--cuda` to require CUDA, and `--prebuilt` or `--source` to choose the image method. CUDA-required mode exits with setup guidance instead of falling back if GPU support is unavailable.

For non-interactive use, set `LLAMA_MODEL` in `.env` or in the environment. For a local file, use `models/name.gguf` after placing it in `models/`. For gated Hugging Face repositories, set `HF_TOKEN` in `.env`. To avoid a download, choose the defer option; the launcher exits without starting the server and asks again next time.

## NVIDIA CUDA

- Windows: automatic detection is the default. Install a current [NVIDIA driver](https://www.nvidia.com/en-us/drivers/). In Docker Desktop, open **Settings > General**, select **Use WSL 2 based engine**, then select **Apply & restart**. Wait for Docker Desktop to start and require GPU mode with `start.bat --cuda` if desired. See Docker's [GPU support guide](https://docs.docker.com/desktop/features/gpu/).
- Linux: automatic detection is the default. Install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html); `docker run --rm --gpus all nvidia/cuda:12.6.3-base-ubuntu22.04 nvidia-smi` must work. You can also require GPU mode with `./start.sh --cuda`.

CUDA startup checks the host driver and Docker GPU pass-through before building or starting the application. The prebuilt CUDA image is checked against its CUDA 12.8.1 driver requirement. CUDA is opt-in. NVIDIA is the only GPU backend configured here; AMD/Intel Vulkan is not claimed.

The source-built images use the `LLAMA_CPP_REF` setting. Prebuilt mode uses the official `ghcr.io/ggml-org/llama.cpp:server` or `server-cuda` image and does not compile llama.cpp locally. The first prebuilt start downloads that image; only the small project launcher layer is built. Upstream prebuilt tags track upstream releases, and upstream notes that CUDA images are built but receive limited CI testing.

## Use the running server

- Start with `start.bat` on Windows or `./start.sh` on Linux. The main menu shows whether the service is running or stopped. Choose **1. Start service / show its address** to start a stopped container without rebuilding, or to display connection details for a running one.
- The default published port is `8080`. If it is occupied, the launcher tries nearby ports and saves the first available port in `.env`. You can still set `LLAMA_PORT` in `.env` to choose a preferred port. The startup panel reports the actual host-to-container mapping.
- Open the address shown in the startup panel in a browser on the machine running Docker. The `/health` endpoint reports readiness, and `/v1/models` lists the loaded model. The OpenAI-compatible chat endpoint is `/v1/chat/completions`; the API base URL is the shown address plus `/v1`.
- When Docker runs on Windows and a client runs inside WSL 2, mirrored networking supports `localhost`. With default NAT networking, get the Windows host IP from WSL with `ip route show | awk '/default/ {print $3; exit}'`, then use `http://<Windows-host-IP>:<port>` as the server address, replacing `<port>` with the port shown by the launcher. The launcher prints a copyable health-check command and API base URL for this case. See Microsoft's [WSL networking guidance](https://learn.microsoft.com/en-us/windows/wsl/networking).
- The server port is published through Docker's host networking. Windows Firewall or VPN rules can affect WSL access. Docker documents port forwarding in its [networking guide](https://docs.docker.com/desktop/features/networking).
- Follow logs with `docker logs -f llama-cpp`. Stop the service from the main menu or with `stop.bat` on Windows or `./stop.sh` on Linux/WSL. These stop actions preserve the container and installation so the main menu can start it again.

Example request from WSL or Linux after choosing the correct base address and port:

```bash
curl http://localhost:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"Hello"}],"max_tokens":64}'
```

## Stop, logs, settings

- Windows: `stop.bat`; Linux: `./stop.sh`. The launcher records the selected backend so stop uses the matching Compose configuration. You may pass `--cuda` to the stop script to override that record.
- Logs: `docker compose -f docker/docker-compose.yml logs -f llama`; for CUDA use `docker compose -f docker/docker-compose.yml -f docker/docker-compose.cuda.yml logs -f llama`.
- Settings in `.env`: `LLAMA_PORT` (8080), `LLAMA_CTX` (8192), `LLAMA_CONTEXT_SHIFT` (false), `LLAMA_MODEL`, `LLAMA_ARG_HF_FILE` (selected GGUF file within a Hugging Face repository), `HF_TOKEN`, `LLAMA_NGL` (GPU layers), and `LLAMA_CPP_REF`.
- Model files persist in `models/`; llama.cpp downloads persist under `cache/`.
- `docker compose -f docker/docker-compose.yml down` stops the CPU service without deleting model/cache data. Include both compose files as above for CUDA. `--rmi local` also removes the built image.

## GPU/model notes

The source-built CUDA profile builds llama.cpp with `GGML_CUDA=ON` and uses NVIDIA CUDA 12.6 container libraries. The prebuilt CUDA profile uses the upstream CUDA-enabled server image. Both request all GPUs through Compose `gpus: all`. The CPU source profile compiles a CPU build. Driver compatibility and available VRAM depend on the host; scripts verify the container sees the NVIDIA GPU but cannot guarantee a particular model fits. CUDA defaults to 99 GPU layers, CPU to 0; set `LLAMA_NGL` in `.env` to adjust.

The image build clones `LLAMA_CPP_REF` (default `master`) from the official llama.cpp repository. For repeatable builds, set this to a release tag or commit before building.
