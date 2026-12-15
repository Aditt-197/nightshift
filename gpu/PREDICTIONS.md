# Predictions, before you rent the GPU

The theory track's loop is: learn the concept, **predict a number**, measure it, explain the gap. Fill in the "your guess" column *before* session 1. The worked maths is below the table if you want to check your reasoning.

| # | Question | Your guess | Measured |
|---|---|---|---|
| 1 | How many GB of VRAM do Qwen3-8B's weights take in bf16? | | |
| 2 | How many tokens of KV cache fit on the 4090 after the weights? (vLLM prints `GPU KV cache size: N tokens` at startup) | | |
| 3 | How many agent conversations (~3.5k tokens each) can run at the same time? | | |
| 4 | Single-request decode speed on the 4090, in tokens/s | | |
| 5 | The same thing on your Mac (Ollama, 4-bit) | | |
| 6 | TTFT for an 8k-token prompt on the 4090 compared with the Mac: how many times faster? | | |
| 7 | Total throughput at concurrency 16 compared with concurrency 1 on the 4090 | | |
| 8 | How long does one eval ticket take on the 4090 compared with your Mac's 43-116 s? | | |

## Worked maths

**Weights.** 8.2B parameters × 2 bytes (bf16) ≈ **16.4 GB**. At 4-bit, the same model is about 5 GB, which is why it fits comfortably on your Mac.

**KV cache per token.** For every token in the context, each layer stores a key and a value vector for each KV head:

```
2 (K and V) × layers × KV heads × head dim × bytes
= 2 × 36 × 8 × 128 × 2 bytes ≈ 147 KB per token
```

Check `num_hidden_layers`, `num_key_value_heads` and `head_dim` yourself in the model's `config.json` on Hugging Face. Notice that Qwen3 has 32 query heads but only 8 KV heads. That's grouped-query attention, and it makes the KV cache 4× smaller than it would otherwise be.

**KV cache budget.** 24 GB × 0.90 (`--gpu-memory-utilization`) ≈ 21.6 GB. Subtract 16.4 GB of weights and roughly 1-2 GB of activations and CUDA graphs, and about **3.5-4 GB** is left. Divide by 147 KB per token and you get roughly **25,000 tokens**.

**Concurrency.** At ~3.5k tokens per agent conversation, about **7 conversations** fit at once. That's not much for a 3 AM alert storm, and it's the case for trying FP8 later: weights shrink to ~8 GB and the KV budget roughly triples.

**Decode speed.** Generating each token means reading every weight from VRAM once. The 4090 has about 1,000 GB/s of memory bandwidth, so the ceiling is 1,000 / 16.4 ≈ **60 tokens/s**, and the real number will be a bit lower. Your Mac reads 5 GB of 4-bit weights at 100-400 GB/s depending on the chip, so its ceiling is 20-80 tokens/s. **Single-stream decode may not be much faster on the GPU at all.** That's the memory-bandwidth point from the theory track, and seeing it in your own numbers is the lesson.

**Where the GPU wins.**
- **Prefill.** Processing the prompt is compute-bound, and the 4090 has far more compute, so expect TTFT on long prompts to be many times faster.
- **Batching.** One read of the weights can serve many requests at once, so total throughput at concurrency 16 should be roughly 8-12× that of concurrency 1, while each stream gets only a bit slower.
