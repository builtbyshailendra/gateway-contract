"""The official OpenAI library for Python."""

import json

import openai

from gateway_contract import clients
from gateway_contract.scenarios import (
    QUESTION,
    STRUCTURED_QUESTION,
    TOOL_QUESTION,
    UNKNOWN_MODEL,
    WEATHER_SCHEMA,
    WEATHER_TOOL,
    too_long_prompt,
)

NAME = "openai (Python)"


def run(scenario, s):
    client = openai.OpenAI(base_url=s["base_url"], api_key=s["api_key"], default_headers=s["headers"], timeout=120)
    model = s["model"]
    ask = [{"role": "user", "content": QUESTION}]
    if scenario == "chat":
        r = client.chat.completions.create(model=model, messages=ask, max_tokens=40)
        return {"text": r.choices[0].message.content}
    if scenario == "stream":
        text = ""
        for chunk in client.chat.completions.create(model=model, messages=ask, max_tokens=40, stream=True):
            if chunk.choices and chunk.choices[0].delta.content:
                text += chunk.choices[0].delta.content
        return {"text": text}
    if scenario in ("tool", "tool-stream"):
        kwargs = {
            "model": model,
            "messages": [{"role": "user", "content": TOOL_QUESTION}],
            "tools": [WEATHER_TOOL],
            "tool_choice": {"type": "function", "function": {"name": "get_weather"}},
            "max_tokens": 100,
        }
        if scenario == "tool":
            m = client.chat.completions.create(**kwargs).choices[0].message
            calls = [{"name": c.function.name, "args": json.loads(c.function.arguments)} for c in m.tool_calls or []]
            return {"tool_calls": calls, "text": m.content}
        with client.chat.completions.stream(**kwargs) as stream:
            final = stream.get_final_completion()
        m = final.choices[0].message
        calls = [{"name": c.function.name, "args": json.loads(c.function.arguments)} for c in m.tool_calls or []]
        return {"tool_calls": calls, "text": m.content}
    if scenario == "stream-usage":
        usage = None
        for chunk in client.chat.completions.create(
            model=model, messages=ask, max_tokens=40, stream=True, stream_options={"include_usage": True}
        ):
            if chunk.usage:
                usage = {"input": chunk.usage.prompt_tokens, "output": chunk.usage.completion_tokens}
        return {"usage": usage}
    if scenario == "structured":
        fmt = {"type": "json_schema", "json_schema": {"name": "weather", "schema": WEATHER_SCHEMA, "strict": True}}
        r = client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": STRUCTURED_QUESTION}], response_format=fmt, max_tokens=100
        )
        text = r.choices[0].message.content
        return {"object": json.loads(text), "text": text}
    if scenario == "unknown-model":
        r = client.chat.completions.create(model=UNKNOWN_MODEL, messages=ask, max_tokens=40)
        return {"text": r.choices[0].message.content}
    if scenario == "too-long":
        r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": too_long_prompt()}], max_tokens=10)
        return {"text": r.choices[0].message.content}
    raise ValueError(scenario)


if __name__ == "__main__":
    clients.main(run)
