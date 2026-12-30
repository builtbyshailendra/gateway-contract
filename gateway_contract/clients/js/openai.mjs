// The official OpenAI library for JavaScript.
import OpenAI from "openai";
import { S, main } from "./common.mjs";

const client = new OpenAI({ baseURL: S.baseURL, apiKey: S.apiKey, defaultHeaders: S.headers, timeout: 120_000 });
const ask = [{ role: "user", content: S.question }];
const forced = {
  messages: [{ role: "user", content: S.toolQuestion }],
  tools: [S.weatherTool],
  tool_choice: { type: "function", function: { name: "get_weather" } },
  max_tokens: 100,
};
const calls = (m) => (m.tool_calls || []).map((c) => ({ name: c.function.name, args: JSON.parse(c.function.arguments) }));

main(async (scenario) => {
  switch (scenario) {
    case "chat": {
      const r = await client.chat.completions.create({ model: S.model, messages: ask, max_tokens: 40 });
      return { text: r.choices[0].message.content };
    }
    case "stream": {
      let text = "";
      const stream = await client.chat.completions.create({ model: S.model, messages: ask, max_tokens: 40, stream: true });
      for await (const c of stream) text += c.choices?.[0]?.delta?.content || "";
      return { text };
    }
    case "tool": {
      const m = (await client.chat.completions.create({ model: S.model, ...forced })).choices[0].message;
      return { tool_calls: calls(m), text: m.content };
    }
    case "tool-stream": {
      const stream = client.chat.completions.stream({ model: S.model, ...forced });
      const m = (await stream.finalChatCompletion()).choices[0].message;
      return { tool_calls: calls(m), text: m.content };
    }
    case "stream-usage": {
      let usage = null;
      const stream = await client.chat.completions.create({
        model: S.model, messages: ask, max_tokens: 40, stream: true, stream_options: { include_usage: true },
      });
      for await (const c of stream) if (c.usage) usage = { input: c.usage.prompt_tokens, output: c.usage.completion_tokens };
      return { usage };
    }
    case "structured": {
      const r = await client.chat.completions.create({
        model: S.model, messages: [{ role: "user", content: S.structuredQuestion }], max_tokens: 100,
        response_format: { type: "json_schema", json_schema: { name: "weather", schema: S.weatherSchema, strict: true } },
      });
      const text = r.choices[0].message.content;
      return { object: JSON.parse(text), text };
    }
    case "unknown-model": {
      const r = await client.chat.completions.create({ model: S.unknownModel, messages: ask, max_tokens: 40 });
      return { text: r.choices[0].message.content };
    }
    case "too-long": {
      const r = await client.chat.completions.create({
        model: S.model, messages: [{ role: "user", content: S.tooLongPrompt() }], max_tokens: 10,
      });
      return { text: r.choices[0].message.content };
    }
  }
  throw new Error(`unknown scenario ${scenario}`);
});
