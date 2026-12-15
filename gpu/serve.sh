#!/usr/bin/env bash
# Start vLLM serving Qwen3-8B with an OpenAI-compatible API on port 8000.
# Runs INSIDE the GPU box (the vllm/vllm-openai image), e.g. as the pod's start command.
#
# Every flag here is a decision worth being able to explain:
#   --dtype bfloat16             full 16-bit weights: ~16.4 GB of the 4090's 24 GB. FP8/AWQ comes later, as an experiment.
#   --max-model-len 16384        longest conversation we accept. The agent peaks around 3.5k tokens; 16k leaves room.
#                                It also caps how much KV cache ONE request can claim.
#   --gpu-memory-utilization .90 vLLM pre-allocates 90% of VRAM: weights + activations + KV cache pool. 10% headroom.
#   --enable-auto-tool-choice    let the model decide when to call tools (what the agent expects)
#   --tool-call-parser hermes    Qwen emits tool calls as <tool_call>{json}</tool_call>; this parser turns that text
#                                into structured tool_calls. (Same problem the agent's text-recovery solves for Ollama.)
#   --reasoning-parser qwen3     moves Qwen3's <think>...</think> out of `content` into `reasoning_content`
#   --api-key                    the endpoint is on the public internet via RunPod's proxy: never leave it open
set -euo pipefail
: "${VLLM_API_KEY:?set VLLM_API_KEY to a long random string}"
MODEL="${MODEL:-Qwen/Qwen3-8B}"

exec vllm serve "$MODEL" \
  --host 0.0.0.0 --port 8000 \
  --dtype bfloat16 \
  --max-model-len 16384 \
  --gpu-memory-utilization 0.90 \
  --enable-auto-tool-choice \
  --tool-call-parser hermes \
  --reasoning-parser qwen3 \
  --api-key "$VLLM_API_KEY" \
  "$@"
