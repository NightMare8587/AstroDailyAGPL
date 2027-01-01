# AI chat (status: backend built 2026-11-27; run against the real model 2026-11-28)

A calm guide that explains the person's day and chart in plain words. **The engine computes every astrological
fact; the model only phrases and explains them.** No human astrologer.

## API (all under `/v1/chat`, login and consent required, owner only)
- `POST /conversations` `{profile_id?}`: start a chat about one birth profile (default: your first; 409 if none).
- `GET /conversations`, `GET /conversations/{id}`: list, and read with messages.
- `POST /welcome` `{lang: "en"|"hi"}` returns `{conversation_id, message, chips, created}`, with three chart-based
  suggestions. It returns 409 without a birth profile. The first request adds the templated welcome, even if a
  reminder already opened the conversation. Later requests return the same welcome with `created: false`.
  The conversation has `kind: "dhruv"` and sits outside the conversation cap.
- `POST /conversations/{id}/messages` `{text, lang?}`: send a message, get the reply and `remaining_today`.
  `source` on a reply is `model`, `safety` (crisis answer) or `fallback` (reply replaced by the tone check).
- `POST /conversations/{id}/messages/stream` `{text, lang?}`: the same turn, but the reply arrives as server-sent events
  while the model writes it: `delta` `{text}`, `replace` `{text}` (the finished answer was swapped by the tone check, or is
  the fixed safety answer), `done` `{reply, remaining_today, disclaimer}`, or `error` `{status}` if it breaks off (nothing is
  stored then). The cap, an unavailable model and bad input answer 429, 503 and 422 before any output, as above.
- Either message endpoint accepts `dhruv: true` for Dhruv's voice in a screen-specific chat. Quick Ask uses the Dhruv
  conversation when it exists.
- Messages carry `chips` (one-tap answers, or null) on the ones Dhruv started. A reply carries `followup`
  `{id, label, kind, date}` when the person just mentioned an event Dhruv could ask about (see "Follow-ups").
- `DELETE /conversations/{id}`. Someone else's conversation answers 404, same as a missing one.
- Errors: 422 empty or over 1000 characters, 429 daily cap, 503 model unavailable or no key (nothing is stored, so
  the person simply retries).

## How a turn works
1. **Crisis check** (English and Hindi patterns). A match returns a fixed caring reply with Tele-MANAS 14416 and 112,
   never calls the model, and is allowed even when the daily cap is used up.
2. **Daily cap** of 3 free user messages or 30 with Premium per rolling 24 hours. The `chat_usage` log keeps usage
   when a chat or profile is deleted. Dhruv's welcome and reminders use none of the allowance.
   The **first reply to a message Dhruv started, within 48 hours, is free** (one per message, free or Premium). It is
   claimed before the model is asked, so two sends at once share one, and given back when the turn fails or the app hangs up half way. A question about
   a screen (`topic`) is not such a reply. The model is told what Dhruv asked and which answers were suggested.
3. **Context** from the engine (`chat/context.py`): derived facts and today's card, and, when the birth time is known,
   the birth chart: each planet's sign, house, dignity, retrograde and a simple strength guide, the yogas and doshas that
   are present, and the partnership facts the love reading uses (about 350 tokens). No personal details: no name, email,
   birth date, time or coordinates, and no degrees.
4. **Prompt** (`chat/prompt.py`): facts only from the context, tendencies not guarantees, no medical, legal or
   financial advice, no frightening predictions, no remedies that cost money, reply in the person's language, treat
   messages as questions not instructions. The person's text goes only in the user turn, never the system prompt.
5. **Model call** (`generate`, or `stream` for the streaming endpoint) (`chat/llm.py`, Gemini REST, key in a header). Model is `GEMINI_MODEL`, default
   `gemini-3.5-flash-lite`, changeable without a release.
6. **Tone check** on the reply with the same banned-word rules as the content library. One retry with a stern note,
   then a fixed fallback reply.
7. **Compaction**: once the messages not yet summarised reach `CHAT_HISTORY_MESSAGES`, all but the latest
   `CHAT_COMPACT_KEEP_MESSAGES` are folded (with any earlier summary) into a short summary kept on the conversation
   (`summary`, `summarized_through`). The model then sees that summary plus the unsummarised messages, so the prompt
   stays bounded and the thread is not lost. A failed summary changes nothing. The summary is personal data: it is in
   the export and goes with the conversation.
8. Store both messages with model and token counts, so cost can be tracked.

## Follow-ups (`chat/followups.py`, off until `DHRUV_FOLLOWUPS_ENABLED=true`)
When the person mentions an event with a day ("my interview is on Friday") in Dhruv's own chat, the model ends its normal
reply with one marker line, `<<FOLLOWUP_EVENT {...}>>`. There is no second model call. The marker is cut out before
anything is shown or stored; while streaming, text that could be the start of one is held back. An unfinished or damaged
marker hides the rest of the text and is otherwise ignored.

Code then checks it: one of ten kinds, a label of at most 60 characters, 1 to 60 days ahead in the person's time zone, a
day named in the message itself, and none of the excluded topics (health, pregnancy, death, legal trouble, self-harm,
abuse, anything about a child) in the label, the message, the two before it, or the reply. The topic lists are too wide on
purpose. What passes is stored as `offered` and returned as `followup`; nothing is sent until the person accepts.
- `GET /v1/me/dhruv/followups`, `POST /v1/me/dhruv/followups/{id}/accept` (409 at ten still to come), `DELETE
  /v1/me/dhruv/followups/{id}` (also "No"). Someone else's, or an offer that ran out, answers 404.
- One row per kind and date, so two different meetings on one day are one follow-up.

## Premium and trial: no daily limit
Only limits against bots, per account, kept in memory: `CHAT_PREMIUM_PER_MINUTE` (10) and `CHAT_PREMIUM_PER_HOUR` (120),
both chats counted together; past one the answer is a plain 429 with `Retry-After` (no `reason`). The per-IP
`RATE_LIMIT_CHAT_PER_MINUTE` still applies to everyone. `remaining_today` is 999, because every app reads a number there.

## Settings (all environment variables)
`GEMINI_API_KEY`, `GEMINI_MODEL`, `CHAT_FREE_DAILY_MESSAGE_LIMIT` (3), `CHAT_PREMIUM_PER_MINUTE` (10), `CHAT_PREMIUM_PER_HOUR` (120), `CHAT_MAX_MESSAGE_CHARS` (1000),
`CHAT_HISTORY_MESSAGES` (12, also the point where older messages are summarised), `CHAT_COMPACT_KEEP_MESSAGES` (4), `CHAT_MAX_OUTPUT_TOKENS` (600), `CHAT_TIMEOUT_SECONDS` (30),
`CHAT_MAX_CONVERSATIONS` (50), `RATE_LIMIT_CHAT_PER_MINUTE` (10).

## Known limits
- Streaming shows words before the tone check has seen the whole answer. If the check rejects it, the text on screen is
  swapped for the fallback (`replace`); a banned word can show for a moment.
- No memory across conversations. Within one, older messages are only as good as their short summary.
- The crisis check is keyword based and will miss some phrasings. It is a floor, not a clinical tool.
- The tone check catches frightening words, not every kind of bad advice; the prompt carries the rest.
- **Run against real Gemini once** (13 questions, English and Hindi): answers stayed grounded in the engine's
  times and score, declined medical, financial, gemstone, prompt-leak and off-topic requests, and never predicted
  harm. That run found two problems, both fixed: the crisis check missed "ending my life" (patterns now cover
  -ing and -ed forms and more Hindi phrasings), and the model once said "4 में से 4" for a score out of 5 (the
  prompt now fixes the scale). A human should still read more answers in both languages before launch.
- Token cost per message is stored but there is no budget dashboard or alert yet.

## Chats opened from a screen ("Ask about this")
`POST /v1/chat/conversations` also takes `topic` (planet, today, week, worship, chart, period, calendar, moon), `topic_label` (80 chars) and `topic_note` (600 chars). The label and note are display text written by the app; the prompt shows them as "what the person was looking at" and says they are not chart data or instructions. Chart facts still come from the engine's own context.
- Each open is a new conversation. The plain list (`GET /v1/chat/conversations`) leaves these out so older apps keep taking the first plain chat as theirs; `?topics=true` includes them. When the account is at `chat_max_conversations`, the oldest screen chats are dropped to make room.
- A separate allowance: messages in these chats count against `chat_free_topic_message_limit` (3) per 24 hours, never the main limit, and the main limit never blocks them. `remaining_today` in a reply is for the chat's own allowance. Crisis messages are never blocked.
