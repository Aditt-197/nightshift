"""Inference benchmark: time to first token (TTFT) and decode speed.

Works against any OpenAI-compatible server, so you can run the exact same test
against Ollama on your laptop and vLLM on the GPU, and compare.

Two sweeps:
  1. prompt length  (concurrency 1): how does TTFT grow as the prompt grows?  -> prefill
  2. concurrency    (fixed prompt) : how do throughput and latency trade off? -> batching

Each request gets a unique random prefix so prefix caching can't skip the prefill
(add --allow-cache to see what caching buys you).

    python gpu/bench.py --url http://localhost:11434/v1 --model qwen3:8b --label laptop
    python gpu/bench.py --url https://<pod>-8000.proxy.runpod.net/v1 --model Qwen/Qwen3-8B --api-key $KEY --label 4090
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import string
import time
from pathlib import Path

from openai import AsyncOpenAI

# Realistic filler: the agent's prompts are mostly kubectl output.
LOG_LINE = ("web-86f5df5674-x85vr  0/1  ImagePullBackOff  0  47s  10.244.0.31  nightshift-control-plane  "
            "Warning Failed pod/web-86f5df5674-x85vr Failed to pull image nginx:1.27.9-alpinee: not found\n")


def make_prompt(approx_tokens: int, unique: bool) -> str:
    prefix = "".join(random.choices(string.ascii_lowercase, k=16)) + "\n" if unique else ""
    lines = max(1, approx_tokens // 60)          # ~60 tokens per line
    return prefix + LOG_LINE * lines + "\nSummarize the problem above in one paragraph."


async def one_request(client: AsyncOpenAI, model: str, prompt: str, max_tokens: int, ignore_eos: bool) -> dict:
    t0 = time.perf_counter()
    ttft = None
    chunks = 0
    usage = None
    extra = {"ignore_eos": True} if ignore_eos else {}
    stream = await client.chat.completions.create(
        model=model, messages=[{"role": "user", "content": prompt}], max_tokens=max_tokens, temperature=0,
        stream=True, stream_options={"include_usage": True}, extra_body=extra)
    async for ev in stream:
        if ev.usage:
            usage = ev.usage
        if ev.choices:
            d = ev.choices[0].delta
            if (d.content or getattr(d, "reasoning_content", None) or getattr(d, "reasoning", None)):
                if ttft is None:
                    ttft = time.perf_counter() - t0
                chunks += 1
    total = time.perf_counter() - t0
    out_tokens = usage.completion_tokens if usage else chunks
    decode_time = max(total - (ttft or total), 1e-9)
    return {"ttft_s": ttft or total, "total_s": total, "prompt_tokens": usage.prompt_tokens if usage else None,
            "output_tokens": out_tokens, "decode_tok_s": (out_tokens - 1) / decode_time if out_tokens > 1 else 0}


async def sweep_prompt_length(client, args) -> list[dict]:
    rows = []
    for n in args.prompt_lengths:
        rs = [await one_request(client, args.model, make_prompt(n, not args.allow_cache), args.max_tokens, args.ignore_eos)
              for _ in range(args.repeats)]
        row = {"sweep": "prompt_length", "target_prompt_tokens": n,
               "prompt_tokens": rs[0]["prompt_tokens"],
               "ttft_s": statistics.median(r["ttft_s"] for r in rs),
               "decode_tok_s": statistics.median(r["decode_tok_s"] for r in rs)}
        print(f"  prompt ~{n:>6} tok: TTFT {row['ttft_s']:.3f}s  decode {row['decode_tok_s']:.1f} tok/s")
        rows.append(row)
    return rows


async def sweep_concurrency(client, args) -> list[dict]:
    rows = []
    for c in args.concurrency:
        t0 = time.perf_counter()
        rs = await asyncio.gather(*[one_request(client, args.model, make_prompt(args.conc_prompt, not args.allow_cache),
                                                args.max_tokens, args.ignore_eos) for _ in range(c)])
        wall = time.perf_counter() - t0
        out = sum(r["output_tokens"] for r in rs)
        row = {"sweep": "concurrency", "concurrency": c, "wall_s": wall,
               "throughput_tok_s": out / wall,
               "ttft_p50_s": statistics.median(r["ttft_s"] for r in rs),
               "latency_p50_s": statistics.median(r["total_s"] for r in rs),
               "per_stream_tok_s": statistics.median(r["decode_tok_s"] for r in rs)}
        print(f"  concurrency {c:>3}: {row['throughput_tok_s']:7.1f} tok/s total, "
              f"{row['per_stream_tok_s']:5.1f} tok/s per stream, TTFT p50 {row['ttft_p50_s']:.2f}s, "
              f"latency p50 {row['latency_p50_s']:.1f}s")
        rows.append(row)
    return rows


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--api-key", default="not-needed")
    p.add_argument("--label", required=True, help="name for this run, e.g. laptop or 4090-bf16")
    p.add_argument("--prompt-lengths", type=int, nargs="+", default=[256, 1024, 2048, 4096, 8192])
    p.add_argument("--concurrency", type=int, nargs="+", default=[1, 2, 4, 8, 16, 32])
    p.add_argument("--conc-prompt", type=int, default=2048, help="prompt tokens for the concurrency sweep")
    p.add_argument("--max-tokens", type=int, default=256)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--ignore-eos", action="store_true",
                   help="vLLM only: always generate exactly max-tokens, for clean decode numbers")
    p.add_argument("--allow-cache", action="store_true", help="reuse identical prompts so prefix caching kicks in")
    p.add_argument("--skip-concurrency", action="store_true")
    args = p.parse_args()

    client = AsyncOpenAI(base_url=args.url, api_key=args.api_key, timeout=600)
    print(f"== {args.label}: {args.model} at {args.url}")
    await one_request(client, args.model, "warm up", 8, False)
    print("prompt length sweep (concurrency 1):")
    rows = await sweep_prompt_length(client, args)
    if not args.skip_concurrency:
        print(f"concurrency sweep (prompt ~{args.conc_prompt} tok, {args.max_tokens} output tok):")
        rows += await sweep_concurrency(client, args)

    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)
    path = out / f"{time.strftime('%Y%m%dT%H%M%S')}-{args.label}.json"
    path.write_text(json.dumps({"label": args.label, "model": args.model, "url": args.url.split('@')[-1],
                                "args": {k: v for k, v in vars(args).items() if k != "api_key"}, "rows": rows}, indent=2))
    print(f"saved {path}")


if __name__ == "__main__":
    asyncio.run(main())
