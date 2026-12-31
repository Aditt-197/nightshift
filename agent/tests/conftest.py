"""A scripted fake model, so the loop can be tested without any LLM running."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace


CUT_OFF = object()


@dataclass
class FakeCall:
    name: str
    args: dict
    id: str = "call_0"

    @property
    def function(self):
        return SimpleNamespace(name=self.name, arguments=json.dumps(self.args))

    def model_dump(self):
        return {"id": self.id, "type": "function",
                "function": {"name": self.name, "arguments": json.dumps(self.args)}}


class FakeClient:
    """Each call to create() returns the next scripted reply: a list of FakeCalls, a str (prose),
    an exception to raise, or CUT_OFF (it hit the token cap)."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot: the agent mutates the list
        reply = self.script.pop(0) if self.script else "I give up."
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str) or reply is CUT_OFF:
            reply, cut = ("", True) if reply is CUT_OFF else (reply, False)
            msg = SimpleNamespace(content=reply, tool_calls=None)
        else:
            cut = False
            calls = [FakeCall(c.name, c.args, id=f"call_{i}") for i, c in enumerate(reply)]
            msg = SimpleNamespace(content="", tool_calls=calls)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason="length" if cut else "stop")], usage=None)
