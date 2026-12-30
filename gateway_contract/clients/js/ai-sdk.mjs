// The AI SDK by Vercel, with its provider for OpenAI-compatible servers.
import { createOpenAICompatible } from "@ai-sdk/openai-compatible";
import { generateText, jsonSchema, Output, streamText, tool } from "ai";
import { S, main } from "./common.mjs";

const provider = createOpenAICompatible({
  name: "server", baseURL: S.baseURL, apiKey: S.apiKey, headers: S.headers,
  includeUsage: true, supportsStructuredOutputs: true,
});
const fn = S.weatherTool.function;
const tools = { get_weather: tool({ description: fn.description, inputSchema: jsonSchema(fn.parameters) }) };
const forced = { tools, toolChoice: { type: "tool", toolName: "get_weather" }, prompt: S.toolQuestion, maxOutputTokens: 100 };
const calls = (list) => list.map((c) => ({ name: c.toolName, args: c.input, ...(c.invalid ? { invalid: true, error: String(c.error?.message ?? c.error) } : {}) }));

// streamText reports errors to onError instead of throwing them.
async function streamed(options) {
  let failure;
  const result = streamText({ ...options, onError: ({ error }) => { failure ??= error; } });
  let text = "";
  try {
    for await (const part of result.textStream) text += part;
  } catch (e) {
    failure ??= e;
  }
  if (failure) throw failure;
  return { result, text };
}

main(async (scenario) => {
  const model = provider(S.model);
  switch (scenario) {
    case "chat":
      return { text: (await generateText({ model, prompt: S.question, maxOutputTokens: 40 })).text };
    case "stream":
      return { text: (await streamed({ model, prompt: S.question, maxOutputTokens: 40 })).text };
    case "tool": {
      const r = await generateText({ model, ...forced });
      return { tool_calls: calls(r.toolCalls), text: r.text };
    }
    case "tool-stream": {
      const { result, text } = await streamed({ model, ...forced });
      return { tool_calls: calls(await result.toolCalls), text };
    }
    case "stream-usage": {
      const { result } = await streamed({ model, prompt: S.question, maxOutputTokens: 40 });
      const u = await result.usage;
      return { usage: { input: u.inputTokens, output: u.outputTokens } };
    }
    case "structured": {
      const r = await generateText({
        model, prompt: S.structuredQuestion, maxOutputTokens: 100,
        output: Output.object({ schema: jsonSchema(S.weatherSchema), name: "weather" }),
      });
      return { object: r.output, text: r.text };
    }
    case "unknown-model":
      return { text: (await generateText({ model: provider(S.unknownModel), prompt: S.question, maxOutputTokens: 40 })).text };
    case "too-long":
      return { text: (await generateText({ model, prompt: S.tooLongPrompt(), maxOutputTokens: 10 })).text };
  }
  throw new Error(`unknown scenario ${scenario}`);
});
