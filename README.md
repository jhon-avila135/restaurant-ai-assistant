# Restaurant AI Assistant

[![CI](https://github.com/jhon-avila135/restaurant-ai-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/jhon-avila135/restaurant-ai-assistant/actions/workflows/ci.yml)

An AI ordering assistant for restaurants, on the web and on **WhatsApp**. Customers chat in natural language to see the menu, ask about hours and payments, and place pickup orders. The assistant uses **Claude with tool use**: the model decides what to do, while the backend owns the menu, the prices and the order, so totals are always exact.

![Chat with the order panel](docs/screenshot.png)

## What it does

- Answers questions about the menu, opening hours, payments and parking from the restaurant's own data.
- Finds dishes by ingredient or diet ("vegetarian", "gluten free").
- Builds the order step by step: add, change and remove items, with a live order panel.
- Reads the order and total back, asks for the customer's name and pickup time, and saves the order only after an explicit confirmation.
- Answers on **WhatsApp** through the official WhatsApp Business Cloud API, with the same assistant and order flow as the web chat.
- Lets restaurant staff list placed orders through a token-protected endpoint.
- Runs without an API key in **demo mode**, a scripted assistant that uses the same tools, so anyone can try it for free.

## How it works

```
Browser chat ──► FastAPI /api/chat ──► ClaudeAssistant ──► Claude API (Messages + tools)
                                            │   ▲
                                 tool calls │   │ tool results
                                            ▼   │
                                       ToolExecutor ──► Cart (per conversation)
                                                    └─► OrderRepository (SQLite)
```

1. The browser sends the message with a random conversation id.
2. `ClaudeAssistant` sends the conversation, a cached system prompt (restaurant facts and rules) and six strict tools: `get_menu`, `search_menu`, `add_to_order`, `remove_from_order`, `view_order` and `place_order`.
3. When Claude calls tools, `ToolExecutor` validates the input again and runs them against the conversation's cart. All results of one turn go back in a single message; failures come back as tool errors so the model can explain or retry.
4. The loop ends when Claude answers in text (at most 8 tool rounds per message).

Design decisions:

- **The model never computes money.** Prices come from `data/menu.json`; totals are summed in cents in `app/orders.py`.
- **Strict tool schemas** (`strict: true`, no extra properties) keep tool inputs valid.
- **Refusal fallback**: requests to models that support it use the server-side fallback beta, so a declined request is retried on a fallback model in the same call. A turn that is still refused is removed from the history so the chat keeps working.
- **Prompt caching** on the system prompt, which is identical on every request.
- **No personal data** beyond the pickup name: the prompt forbids asking for phones, addresses or card data.

## Run it

Requirements: Python 3.11+ (or Docker).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # optional: add ANTHROPIC_API_KEY to use Claude
uvicorn app.main:app --reload --env-file .env
```

Open http://localhost:8000. Without `ANTHROPIC_API_KEY` the header shows **modo demo**; with a key it shows **con IA**.

With Docker:

```bash
docker build -t restaurant-ai-assistant .
docker run -p 8000:8000 --env-file .env -v restaurant-orders:/app/storage restaurant-ai-assistant
```

## WhatsApp

The same assistant answers on WhatsApp through Meta's official **WhatsApp Business Cloud API**. Each phone number gets its own conversation and order.

```
Customer on WhatsApp ──► Meta ──► POST /webhooks/whatsapp ──► assistant ──► Graph API ──► reply on WhatsApp
```

- **Signature check**: every webhook call must carry a valid `X-Hub-Signature-256` made with your app secret, so only Meta can talk to the bot.
- **Fast acknowledgement**: the webhook answers Meta immediately and replies in the background, so slow AI answers never cause timeouts.
- **No double replies**: Meta can deliver the same message twice; repeated message ids are answered once.
- **Non-text messages** (audio, images, stickers) get a polite "text only" answer.

Setup:

1. In [Meta for Developers](https://developers.facebook.com/), create an app with the **WhatsApp** product and note the phone number id, an access token and the app secret.
2. Set `WHATSAPP_VERIFY_TOKEN` (any random string you choose), `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` and `WHATSAPP_APP_SECRET`, and start the app on a public HTTPS address.
3. In the WhatsApp configuration of the app, set the callback URL to `https://<your-domain>/webhooks/whatsapp`, enter the same verify token, and subscribe to the `messages` field.

The WhatsApp channel is covered by tests that replay Meta's webhook payloads and check the exact Graph API request sent back.

### WhatsApp through Twilio (live demos)

Meta asks a business to verify itself before its number can send messages. For demos before that, the same assistant also answers through the **Twilio WhatsApp sandbox**:

```
Customer on WhatsApp ──► Twilio ──► POST /webhooks/twilio ──► assistant ──► TwiML reply ──► WhatsApp
```

- The reply travels back in the webhook response (TwiML), so no outgoing API call or extra credentials are needed.
- Every request must carry a valid `X-Twilio-Signature` made with your auth token. The check is tested against a signature produced by Twilio's official validator.
- Each WhatsApp number gets its own conversation and order, as on the other channels.

Setup: set `TWILIO_AUTH_TOKEN` and `TWILIO_WEBHOOK_URL` (the exact public URL of `/webhooks/twilio`), then paste that URL in the Twilio console under **Messaging → Try it out → WhatsApp sandbox → When a message comes in** (method `POST`).

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | Enables Claude. Without it the demo assistant runs. |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Model id. `claude-haiku-5-5` is the low-cost option for high-volume chat. |
| `CLAUDE_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh` or `max`. Short chat replies do well at `low`. |
| `DEMO_MODE` | `false` | Forces the demo assistant even when a key is set. |
| `ADMIN_TOKEN` | empty | Enables `GET /api/orders` (header `X-Admin-Token`). Disabled when empty. |
| `DATABASE_PATH` | `orders.db` | SQLite file for placed orders. |
| `WHATSAPP_VERIFY_TOKEN` | empty | Token Meta sends when you register the webhook. |
| `WHATSAPP_ACCESS_TOKEN` | empty | Token used to send messages through the Graph API. |
| `WHATSAPP_PHONE_NUMBER_ID` | empty | WhatsApp Business phone number id. |
| `WHATSAPP_APP_SECRET` | empty | App secret used to verify webhook signatures. |
| `WHATSAPP_API_VERSION` | `v21.0` | Graph API version. |
| `TWILIO_AUTH_TOKEN` | empty | Twilio auth token, used to verify webhook signatures. |
| `TWILIO_WEBHOOK_URL` | empty | Public URL of `/webhooks/twilio`, exactly as entered in Twilio. |

## Adapt it to another business

The restaurant lives in two files:

- `data/restaurant.json`: name, address, opening hours and FAQ answers.
- `data/menu.json`: items with id, category, price, description and tags.

Edit them and restart; the tools, the categories in the tool schema and the system prompt update automatically. The same structure works for a coffee shop, a bakery or any business that takes simple orders.

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/chat` | `{session_id, message}` → `{reply, order, placed_order, mode}` |
| `POST` | `/api/reset` | Forget a conversation. |
| `GET` | `/api/orders` | Latest placed orders (needs `X-Admin-Token`). |
| `GET` | `/api/restaurant` | Restaurant name and assistant mode. |
| `GET` | `/health` | Health check. |
| `GET`/`POST` | `/webhooks/whatsapp` | WhatsApp Cloud API webhook (only when WhatsApp is configured). |
| `POST` | `/webhooks/twilio` | Twilio WhatsApp webhook (only when Twilio is configured). |

Interactive docs at `/api/docs`.

## Tests

```bash
pytest -q
ruff check . && ruff format --check .
```

The test suite covers the order rules, every tool, the Claude tool loop (with a fake API client, so no key and no cost), refusals and API errors, the demo assistant, the HTTP API and both WhatsApp webhooks (Meta and Twilio). CI runs lint, tests and a Docker build with a smoke test on every push.

## Project layout

```
app/
  main.py        HTTP API and conversation store
  assistant.py   Claude tool loop and the demo assistant
  tools.py       Tool schemas and their implementation
  whatsapp.py    WhatsApp Cloud API webhook parsing, signature check and sender
  twilio_whatsapp.py  Twilio WhatsApp webhook parsing, signature check and TwiML reply
  orders.py      Cart, totals and SQLite storage
  menu.py        Restaurant data and menu search
  config.py      Settings from environment variables
  static/        Web chat (HTML, CSS, JavaScript)
data/            Restaurant information and menu
tests/           pytest suite
```

## License

MIT — see [LICENSE](LICENSE).
