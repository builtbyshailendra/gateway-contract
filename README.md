# gateway-contract

gateway-contract runs the client libraries that apps really use against an OpenAI-compatible server, and shows which calls break.

Ollama, vLLM, llama.cpp, LiteLLM and many gateways say they are "OpenAI-compatible". Other testers check the server's answers against OpenAI's API description. But an app doesn't read the description. It uses a library, like OpenAI's own client or LangChain, and each library is strict in its own places. gateway-contract makes the same eight calls with four libraries, through a small proxy that records every request and answer. So when a call breaks, you see which library broke, what it raised, and the bytes from the server that caused it.

| Library | Language |
|---|---|
| `openai` | Python |
| `langchain-openai` (`ChatOpenAI`) | Python |
| `openai` | JavaScript |
| `ai` with `@ai-sdk/openai-compatible` (the AI SDK by Vercel) | JavaScript |

| Call | What passes |
|---|---|
| `chat` | An answer with text. |
| `stream` | The same, as a stream. |
| `tool` | A forced call of `get_weather(city)`, with arguments that the library hands over as an object. |
| `tool-stream` | The same, as a stream. |
| `stream-usage` | Token counts at the end of a stream, when the client asks for them. |
| `structured` | JSON that fits a schema. |
| `unknown-model` | One clear 4xx error, without retries. |
| `too-long` | One clear 4xx error for a prompt of 300,000 words. An answer counts as a warning, because it doesn't tell the client whether the server read the whole prompt. |

## Which server mistakes break which library

The repository has a fake server with fixed answers. It answers correctly, or it makes one of nine mistakes in the format of its answers. The `ci` workflow runs all four libraries against each mistake on every push, and fails if this table changes:

<!-- deviations -->
| The server … | openai (Python) 3.76.1 | LangChain (Python) 1.8.11 | openai (JavaScript) 7.82.1 | AI SDK (JavaScript) 3.0.112 |
|---|---|---|---|---|
| is correct | works | works | works | works |
| tool call arguments come as a JSON object, not as a string | breaks: tool, tool-stream | breaks: tool, tool-stream | breaks: tool, tool-stream | breaks: tool, tool-stream |
| streamed tool call parts have no index | breaks: tool-stream | breaks: tool-stream | breaks: tool-stream | works |
| a tool call ends with finish_reason stop, not tool_calls | works | works | works | works |
| a stream ends without data: [DONE] | works | works | works | works |
| errors come as plain text, not as an OpenAI error object | works | works | works | works |
| an unknown model or a too long prompt gets status 500, not 404 or 400 | breaks: unknown-model, too-long | breaks: unknown-model, too-long | breaks: unknown-model, too-long | breaks: unknown-model, too-long |
| a stream has no token counts, although the client asked for them | breaks: stream-usage | breaks: stream-usage | breaks: stream-usage | breaks: stream-usage |
| a stream is sent with Content-Type application/json | works | works | works | works |
| the model writes the tool call as text in content, not in tool_calls | breaks: tool, tool-stream | breaks: tool, tool-stream | breaks: tool, tool-stream | breaks: tool, tool-stream |

<!-- /deviations -->

Three things surprised me:

- A 500 for a mistake in the request makes every library try two more times, so the caller waits for three answers and then gets an error that says "server error".
- Without an `index` in the streamed tool call parts, LangChain raises nothing. It returns two tool calls, one of them without a name, and the arguments are empty.
- Every library accepts a stream without `data: [DONE]`, and none of them complains about `finish_reason: stop` after a tool call.

## Real servers

<!-- servers -->
The `servers` workflow starts each server on GitHub's free machines, without a graphics card, with a model of 0.5 billion parameters (Qwen2.5 0.5B Instruct). Every library made every call three times: 96 calls per server. These are the results of [this run](https://github.com/builtbyshailendra/gateway-contract/actions/runs/52813551481) on 30 December 2026. The workflow runs again every Monday.

| Server | Passed | Warnings | Failed | What didn't pass |
|---|---|---|---|---|
| vLLM 0.36.0 (CPU image) | 96 | 0 | 0 | vLLM 0.29.0 gave the same result in an earlier run. |
| Ollama 0.40.26 | 84 | 12 | 0 | `too-long`: it answered a prompt of 300,000 words without an error. [Its own log](https://github.com/builtbyshailendra/gateway-contract/actions/runs/52827500433) says `truncating input prompt limit=2050 prompt=300030`, so it kept 2,050 of 300,030 tokens. The client doesn't hear about that. |
| LiteLLM 1.116.0, in front of the same Ollama | 84 | 12 | 0 | `too-long`: the same, passed through from Ollama. |
| llama.cpp server (image digest `78a923e7…`) | 84 | 0 | 12 | `unknown-model`: it answered with its one loaded model, whatever model name the client sent. That is how llama.cpp works with one model, but a mistyped model name goes unnoticed. |

The four libraries agreed on every call: when one passed, all passed. With these servers and this model, nothing broke a library. The differences were in what the servers do with a request that should fail.
<!-- /servers -->

## Run it

You need Python 3.10 or newer and Node.js 20 or newer. The JavaScript libraries are installed once, from the lock file in this repository, into `~/.cache/gateway-contract`.

```sh
pip install git+https://github.com/builtbyshailendra/gateway-contract
gateway-contract run --base-url http://localhost:11434/v1 --model qwen2.5:0.5b
```

`--base-url` is what you would give OpenAI's client. If the server wants a key, put it in an environment variable and name that variable with `--api-key-env`. The Python libraries are the ones installed next to gateway-contract, so you test the versions that your app uses. Other options: `--clients`, `--calls`, `--repeat`, `--jobs`, `--timeout` and `--report`.

The result is a table in the terminal, and a JSON report with every request and answer, shortened to 1,500 characters each. In GitHub Actions the table also goes into the job summary. The exit code is 1 when a call failed.

To see the deviation table on your machine: `gateway-contract deviations`. To try one mistake by hand: `gateway-contract fake --deviation no-tool-index`, then run against `http://127.0.0.1:8090/v1` with the model `fake-model`.

## What it can't do

- It tests chat completions only. It doesn't test `/v1/responses`, embeddings, images or audio.
- Four libraries, eight calls. A library or a call that isn't on the list isn't tested.
- With a real model, a failed tool call or a bad JSON object can be the model's fault, not the server's. Use `--repeat` and read the recorded answer before you blame the server.
- It sends at most a few calls at a time. It doesn't test load, rate limits or long streams.
- It doesn't check whether the answers are right, only whether the libraries can read them.

## License

MIT
