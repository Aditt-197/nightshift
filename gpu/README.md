# GPU inference (stage 3)

The goal of session 1 is to serve the agent's model on a rented RTX 4090 with vLLM, point the agent at it, and measure what changes. There's no Kubernetes on the GPU yet; k3s and KServe come in session 2, once you've seen the bare server work.

**Budget:** about 1-2 hours. RunPod lists the 4090 from $0.89/hr on Secure Cloud, and Community Cloud is usually cheaper. Expect **$1-3 per session**. Load $10 of prepaid credit, never more.

## 0. Before you rent (free)

1. Fill in the guesses in [PREDICTIONS.md](PREDICTIONS.md).
2. Benchmark your laptop so you have something to compare against (Ollama must be running):
   ```
   make bench-laptop
   ```
   The concurrency sweep is skipped on the laptop because Ollama queues requests by default.

## 1. Rent the GPU

In RunPod, go to **Pods**, then **Deploy**, and pick an **RTX 4090**. Then:

- **Template:** a custom container. Image `vllm/vllm-openai:latest`.
- **Container disk:** 40 GB (model is ~16 GB). **No network volume:** a volume keeps billing after you stop.
- **Expose HTTP port:** `8000`.
- **Environment variable:** `VLLM_API_KEY` = a long random string. Generate one with `openssl rand -hex 24` and keep it in your password manager.
- **Start command:** paste the `vllm serve ...` line from [serve.sh](serve.sh) with the key filled in, or copy `serve.sh` onto the pod and run it.

Startup downloads the model and takes 3-6 minutes. In the pod's logs, find and record:
- `GPU KV cache size: ... tokens` (prediction 2)
- `Maximum concurrency for 16384 tokens per request: ...x`

Your endpoint is `https://<pod-id>-8000.proxy.runpod.net/v1`.

## 2. Measure

```
export GPU_URL=https://<pod-id>-8000.proxy.runpod.net/v1 GPU_KEY=<your key>
.venv/bin/python gpu/bench.py --url $GPU_URL --model Qwen/Qwen3-8B --api-key $GPU_KEY --label 4090-bf16 --ignore-eos
```

The benchmark runs from your laptop, so every TTFT includes the internet round trip, roughly 50-150 ms. That's fine for comparisons. For pure server numbers, run it from the pod's web terminal against `http://localhost:8000/v1`.

## 3. Run the agent and the eval against it

```
NIGHTSHIFT_MODEL_URL=$GPU_URL NIGHTSHIFT_MODEL=Qwen/Qwen3-8B NIGHTSHIFT_API_KEY=$GPU_KEY make investigate
NIGHTSHIFT_MODEL_URL=$GPU_URL NIGHTSHIFT_MODEL=Qwen/Qwen3-8B NIGHTSHIFT_API_KEY=$GPU_KEY make eval RUNS=3
```

This is the payoff of the one-URL design: the agent code doesn't change.

**Watch for:**
- **Does vLLM's tool-call parser handle Qwen's calls?** If it doesn't, the trace shows `RECOVERED` lines.
- **How does `model s` per ticket compare with your laptop eval?**
- **Same model family, different serving setup:** Ollama runs a 4-bit build, vLLM runs full bf16. Do the verdicts change?

## 4. Tear down. Every time.

In RunPod, use **Terminate**, not Stop. A stopped pod still bills for its disk. Then check that the billing page shows nothing running.

## Privacy note for the demo story

In the lab, cluster data travels to RunPod over HTTPS, which is fine because it's synthetic. In the bank scenario, the GPU would sit inside the bank's own environment. That's why the end state runs on infrastructure "they already have," and why everything is built from portable open tools rather than one cloud's managed AI service.
