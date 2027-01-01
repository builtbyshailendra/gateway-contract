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

## Switching providers in the middle of a tool call

An application streams a tool call from one provider, the provider fails halfway, and the application moves to another. If it joins what the first provider sent to what the second one sends, it can run a tool with broken arguments, or with arguments that parse but that nobody asked for. If it asks again from the start after the tool has already run, the tool runs twice.

`gateway-contract failover` scripts those failures with two local fake providers and drives them with the real openai Python client (3.76.1, on httpx2 2.18.4, retries off, 0.5 s read timeout). It compares two consumers:

- **Keeps attempts apart:** every attempt has its own id, sent to the provider as `X-Attempt-Id`, and its own buffer. A tool call is used only when one attempt delivered all of it: a start with an id and a name, arguments that parse and fit the tool, and `finish_reason: tool_calls`. Anything less is held with the exact reason, and the whole request goes to the next provider. Once the tool has run, only the request that carries the tool's result is ever sent again.
- **Joins whatever arrives:** one buffer across attempts, the end of a stream taken as the end of the call, and the turn started again from the user's message if the final answer fails.

The failure points and the expected results were written down before the code ([failover_scenarios.json](gateway_contract/failover_scenarios.json)). Five runs of each, one local run:

<!-- failover -->
| Failure point | Keeps attempts apart | Joins whatever arrives | Tool runs (apart / joined) | Apart: switch after the failure | Apart: whole turn |
|---|---|---|---|---|---|
| no failure | complete | complete | 1 / 1 | — | 5 ms |
| refusal before output | complete | complete | 1 / 1 | 4 ms | 6 ms |
| disconnect in the middle of the arguments | complete | malformed | 1 / 0 | 4 ms | 7 ms |
| a clean-looking end in the middle of the arguments (no finish_reason, no [DONE]) | complete | malformed | 1 / 0 | 4 ms | 6 ms |
| timeout after the tool has run | complete | duplicate effect | 1 / 2 | 3 ms | 508 ms |
| control: fragments from two attempts that make valid JSON together | unavailable | malformed | 0 / 1 | — | 4 ms |
<!-- /failover -->

In the control, provider A sends `{"city": "Pu` and drops, and provider B sends only `ri"}` for a call it never started. Joined, that is `{"city": "Puri"}`: valid JSON, a real city, and not the one the user asked about. The consumer that joins runs the tool for Puri and answers about Puri. The consumer that keeps attempts apart runs nothing and says why: "arguments for a tool call this attempt never started (no id or name)". With no third provider, that turn ends with no answer, which is the right result here.

What the openai client tells the application at each point:

| Failure | What the client raised |
|---|---|
| HTTP 503 before any output | `openai.InternalServerError` |
| connection dropped in the middle of the arguments | `openai.APIConnectionError`, while reading the stream |
| stream ended cleanly in the middle of the arguments | nothing: the loop just ends, and the only sign is the missing `finish_reason` |
| no bytes for 0.5 s | `openai.APITimeoutError`, while reading the stream |
| arguments for a call that was never started | nothing: it hands over a tool-call part with no id and no name |

At which byte is it too late to switch providers without the user noticing? For a tool call, the answer is not a byte in the stream but the moment the tool runs. Before that, the application can drop everything the failed attempt sent and ask again anywhere. After it, the only safe request to repeat is the one that carries the tool's result. For text streamed to a person, the same moment comes with the first word shown; that case is not tested here.

[docs/failover.html](docs/failover.html) shows the two streams in color, the tool journal, and what the application sees, for each failure point and each consumer. The recorded run is [results/failover.json](results/failover.json). Limits: fake providers and one client library; real providers fail in more ways, and this doesn't test JavaScript clients or LangChain.

## Run it

You need Python 3.10 or newer and Node.js 20 or newer. The JavaScript libraries are installed once, from the lock file in this repository, into `~/.cache/gateway-contract`.

```sh
pip install git+https://github.com/builtbyshailendra/gateway-contract
gateway-contract run --base-url http://localhost:11434/v1 --model qwen2.5:0.5b
```

`--base-url` is what you would give OpenAI's client. If the server wants a key, put it in an environment variable and name that variable with `--api-key-env`. The Python libraries are the ones installed next to gateway-contract, so you test the versions that your app uses. Other options: `--clients`, `--calls`, `--repeat`, `--jobs`, `--timeout` and `--report`.

The result is a table in the terminal, and a JSON report with every request and answer, shortened to 1,500 characters each. In GitHub Actions the table also goes into the job summary. The exit code is 1 when a call failed.

To see the deviation table on your machine: `gateway-contract deviations`. To run the failover test: `gateway-contract failover`; it exits 1 if the consumer that keeps attempts apart misses an expected result. To try one mistake by hand: `gateway-contract fake --deviation no-tool-index`, then run against `http://127.0.0.1:8090/v1` with the model `fake-model`.

## What it can't do

- It tests chat completions only. It doesn't test `/v1/responses`, embeddings, images or audio.
- Four libraries, eight calls. A library or a call that isn't on the list isn't tested.
- With a real model, a failed tool call or a bad JSON object can be the model's fault, not the server's. Use `--repeat` and read the recorded answer before you blame the server.
- It sends at most a few calls at a time. It doesn't test load, rate limits or long streams.
- It doesn't check whether the answers are right, only whether the libraries can read them.

## License

MIT
