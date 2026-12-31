"""All settings come from environment variables, so swapping the model is a config change.

The one that matters most is NIGHTSHIFT_MODEL_URL. Today it points at Ollama on
your laptop; in stage 3 it points at vLLM on the GPU box. The agent code never changes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    model_url: str      # any OpenAI-compatible /v1 endpoint
    model: str          # model name as that server knows it
    api_key: str        # Ollama ignores it; hosted APIs need it
    model_timeout_s: float  # per model call; a laptop model takes 10-30s, so 180s means something is wrong
    kubeconfig: Path    # the AGENT's kubeconfig (lab/agent.kubeconfig), never yours
    namespace: str      # the only namespace the agent looks at
    max_steps: int      # hard cap on tool calls per investigation
    audit_dir: Path
    # diagnose (phase 1 of v2): a separate, read-only identity that can see more namespaces
    diagnose_kubeconfig: Path
    diagnose_model: str
    read_namespaces: list[str]
    report_dir: Path

    @classmethod
    def from_env(cls) -> "Config":
        e = os.environ.get
        return cls(
            model_url=e("NIGHTSHIFT_MODEL_URL", "http://localhost:11434/v1"),
            model=e("NIGHTSHIFT_MODEL", "qwen3:8b"),
            api_key=e("NIGHTSHIFT_API_KEY", "not-needed"),
            model_timeout_s=float(e("NIGHTSHIFT_MODEL_TIMEOUT", "180")),
            kubeconfig=Path(e("NIGHTSHIFT_KUBECONFIG", str(REPO_ROOT / "lab" / "agent.kubeconfig"))),
            namespace=e("NIGHTSHIFT_NAMESPACE", "demo"),
            max_steps=int(e("NIGHTSHIFT_MAX_STEPS", "12")),
            audit_dir=Path(e("NIGHTSHIFT_AUDIT_DIR", str(REPO_ROOT / "audit"))),
            diagnose_kubeconfig=Path(e("NIGHTSHIFT_DIAGNOSE_KUBECONFIG", str(REPO_ROOT / "lab" / "diagnoser.kubeconfig"))),
            # the same model as above, saved with a bigger context window (see agent/Modelfile)
            diagnose_model=e("NIGHTSHIFT_MODEL", "nightshift-qwen3:8b"),
            read_namespaces=[n.strip() for n in e("NIGHTSHIFT_READ_NAMESPACES", "demo,payments").split(",") if n.strip()],
            report_dir=Path(e("NIGHTSHIFT_REPORT_DIR", str(REPO_ROOT / "reports"))),
        )
