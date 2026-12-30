#!/bin/sh
set -eu

for voice in en_US-hifi_tts_92-medium nl_BE-rdh-medium; do
    if [ ! -s "/voices/$voice.onnx" ] || [ ! -s "/voices/$voice.onnx.json" ]; then
        python -m piper_tts.download_voices --data-dir /voices "$voice"
    fi
done

exec python -m piper_tts.http_server --host 0.0.0.0 --data-dir /voices -m en_US-hifi_tts_92-medium
