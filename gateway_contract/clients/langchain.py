"""LangChain's ChatOpenAI."""

from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from gateway_contract import clients
from gateway_contract.scenarios import (
    QUESTION,
    STRUCTURED_QUESTION,
    TOOL_QUESTION,
    UNKNOWN_MODEL,
    WEATHER_TOOL,
    too_long_prompt,
)

NAME = "LangChain (Python)"


class Weather(BaseModel):
    city: str
    temperature_c: float


def run(scenario, s):
    def llm(**extra):
        return ChatOpenAI(
            base_url=s["base_url"],
            api_key=s["api_key"],
            default_headers=s["headers"],
            model=extra.pop("model", s["model"]),
            timeout=120,
            max_tokens=extra.pop("max_tokens", 40),
            **extra,
        )

    if scenario == "chat":
        return {"text": llm().invoke(QUESTION).content}
    if scenario == "stream":
        return {"text": "".join(c.content for c in llm().stream(QUESTION) if isinstance(c.content, str))}
    if scenario in ("tool", "tool-stream"):
        bound = llm(max_tokens=100).bind_tools([WEATHER_TOOL], tool_choice="get_weather")
        if scenario == "tool":
            m = bound.invoke(TOOL_QUESTION)
        else:
            m = None
            for chunk in bound.stream(TOOL_QUESTION):
                m = chunk if m is None else m + chunk
        calls = [{"name": c["name"], "args": c["args"]} for c in m.tool_calls]
        bad = [
            {"name": c.get("name"), "error": c.get("error"), "args": c.get("args")} for c in getattr(m, "invalid_tool_calls", [])
        ]
        return {"tool_calls": calls, "invalid_tool_calls": bad, "text": m.content}
    if scenario == "stream-usage":
        m = None
        for chunk in llm(stream_usage=True).stream(QUESTION):
            m = chunk if m is None else m + chunk
        u = m.usage_metadata or {}
        return {"usage": {"input": u.get("input_tokens"), "output": u.get("output_tokens")}}
    if scenario == "structured":
        out = llm(max_tokens=100).with_structured_output(Weather, method="json_schema", strict=True).invoke(STRUCTURED_QUESTION)
        return {"object": out.model_dump() if out is not None else None}
    if scenario == "unknown-model":
        return {"text": llm(model=UNKNOWN_MODEL).invoke(QUESTION).content}
    if scenario == "too-long":
        return {"text": llm(max_tokens=10).invoke(too_long_prompt()).content}
    raise ValueError(scenario)


if __name__ == "__main__":
    clients.main(run)
