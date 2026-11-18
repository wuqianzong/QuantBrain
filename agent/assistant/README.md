# QuantBrain Telegram assistant

Ask about the QuantBrain consoles in plain language through Telegram
(@QuantBrainAlertBot, the same bot that sends the console's notifications).
Examples: "How is live doing today?", "Any open positions on demo?", "Last 5
closed trades and P/L", "Any warnings?", "Is the strategy drifting?".

## How it works

1. Telegram long polling (outbound only; no port is opened). Only the chat ID
   in `QB_NOTIFY_TELEGRAM_CHAT_ID` is answered; everyone else is ignored and
   logged.
2. The model chooses from six read-only console tools (`console_tools.py`):
   overview, open positions, closed trades, recent activity, drift, strategy
   settings. They only send HTTP GET requests to the consoles on this
   machine.
3. The model answers from the tool results. Every number in the answer is
   checked against the tool results; an unsupported figure gets one
   correction attempt, then is flagged in the reply.

## Guarantees enforced in code

- Read-only: the tool module has no write path, so the assistant cannot place,
  close or modify trades or change settings, whatever it is asked.
- Only the operator's chat is answered.
- Account IDs, tokens and internal paths are stripped before data reaches the
  model.
- One assistant process at a time (a lock prevents two Telegram pollers).

## Models: the shared free Gemini pool

The assistant uses the shared pool in `agent/llm/`, which any QuantBrain agent
can use (`from agent.llm import shared_pool, ask`).

- The pool rotates through the keys in `agent/llm/.gemini_keys` (one per line,
  git-ignored) and the models `gemini-3.5-flash-lite`, then
  `gemini-3.1-flash-lite`.
- A daily-quota 429 retires that key for that model until the Pacific-time
  reset. The retirement is recorded in `agent/llm/state/gemini_pool.json`,
  which every agent process shares, so no agent retries keys another has used
  up. Keys appear there only as fingerprints.
- A per-minute 429 only cools that key down for 65 seconds.

A typical question uses 2-3 calls. Set `ASSISTANT_MODELS` to give the
assistant its own model order; other providers can be added behind the
`ChatModel` protocol.

Console data (positions, P/L, balances) is sent to Google's Gemini free tier,
which may use it to improve its models. Account IDs and tokens are never sent.

## Run

Double-click `Start QuantBrain Assistant.command` (macOS) or
`Start QuantBrain Assistant.bat` (Windows) in the repository folder. Keep the
window open; press Control-C there to stop it. From a terminal:

```bash
python -m agent.assistant quota          # keys left per model today
python -m agent.assistant ask "how is live doing?"   # local test, no Telegram
python -m agent.assistant run            # answer on Telegram (keep running)
```

Configuration comes from the environment or `agent/assistant/.env`:

- `ASSISTANT_TELEGRAM_ENV_FILE` is where the bot token and chat ID are read
  (default `.env.live`).
- `ASSISTANT_MODELS` and `ASSISTANT_CONSOLES` set the model order and console
  addresses. Keys and the quota record are configured in `agent/llm`.

Tests: `python -m unittest discover -s agent/assistant/tests -t .` and
`python -m unittest discover -s agent/llm/tests -t .`
