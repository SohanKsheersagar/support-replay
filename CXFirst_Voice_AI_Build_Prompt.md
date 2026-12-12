# Build prompt for a CXfirst.ai Voice AI portfolio project

## Build scope clarification

Treat the two references to a 20-conversation dataset as one canonical dataset, not 40 separate cases. Create 20 reviewed cases total: 10 development cases available to the patch generator and replay gate, and 10 held-out cases excluded from patch-worker inputs and retrieval. Ensure the category balance below covers the complete set and that each split remains useful on its own. Do not duplicate cases to satisfy both sections.

Deliver the project in runnable stages. First complete the deterministic guided-support foundation, then add browser voice, cross-channel follow-up and outcome evidence, and finally candidate replay and approval. At every stage, retain a usable app and document which later acceptance scenarios are still pending. Do not describe an unfinished stage as complete.

For a public demo, treat each browser session as an untrusted tenant boundary: use unguessable session IDs, enforce customer ownership in every database query and mutation, and never accept customer ownership from model arguments. Since demo identities are synthetic, no account login is required. Document that limitation and apply conservative request limits to routes that write tickets or invoke live providers.

For the first implementation stage, the minimum acceptance slice is: resettable SQLite fixtures; server-created customer sessions; customer-scoped order lookup; deterministic tracking responses; an idempotent missing-delivery ticket; event history; a browser storefront with customer switching; and a support console at a discoverable route. Keep live providers disabled unless configured, and make the no-key experience the default.

Act as a product-minded full-stack engineer. Build a working, independently branded portfolio prototype called **Support Replay**. Its main feature is **verifying support outcomes across voice, chat and human follow-up, then using those verified outcomes to test agent improvements**. The reviewer should be able to choose a fictional customer, make a browser call, see what the agent actually achieved, and follow an unresolved issue through a human handoff to a verified result. Implement and verify the working app before describing it as complete.

## Company context and product fit

CXfirst.ai builds business-to-business customer support software for markets including global e-commerce and retail. **CommX** automates customer conversations and escalates complex cases. **InsightX** monitors conversations and scores service quality. **CrmX** routes support work and coordinates resolution across teams and systems. **AssistX** gives human agents guidance and summaries. Its LinkedIn description pairs robust AI with a blended AI approach and says its MVP delivers business insights for as little as $0.025. Attribute that figure to the company's MVP insight claim. Keep it out of prototype pricing and avoid assuming the company charges that amount for a call or a resolved issue.

CXfirst's homepage already describes learning from feedback and refining guardrails. Its article on continuous improvement also discusses draft changes for human approval, dry tests and measuring repeat contacts. Use voice, ticketing and call review to demonstrate one concrete proposed workflow: an outcome record that shows independently checkable evidence, accounts for repeat contact and attributes the result to AI or human assistance. Use that record when evaluating an agent change. Pitch it as a proof of concept that could fit the published workflow. The exact scope of CXfirst's internal capabilities and the friend's assignment remain unverified. Use fictional data and an independent design.

The public Voice AI hiring material emphasizes designing conversation flows, handling interruptions and edge cases, connecting tools and APIs, analyzing conversations and continuously improving agent behavior. Use the demo to show those abilities directly.

- [CXfirst.ai and its public feedback-loop description](https://cxfirst.ai/)
- [CXfirst.ai on dry testing, human approval and repeat contacts](https://cxfirst.ai/agentic-ai-customer-experience-real-time-analytics/)
- [CXfirst.ai company profile and outcome-based positioning](https://www.linkedin.com/company/cxfirstai/)
- [E-commerce solutions](https://cxfirst.ai/industry/ecommerce/)
- [CommX](https://cxfirst.ai/commx/), [InsightX](https://cxfirst.ai/insightx/), [CrmX](https://cxfirst.ai/crmx/) and [AssistX](https://cxfirst.ai/assistx/)
- [Public hiring context](https://www.carrerlift.in/jobs/cxfirst-ai-prompt-engineer-voice-ai-conversational-ai-bengaluru-udaipur-0677ab91)

## Stack and app structure

Use **Python, FastAPI, the OpenAI Python SDK, local Kokoro TTS, SQLite and pytest**. Use a lightweight browser UI with JavaScript or TypeScript for mic capture and playback. Keep the live turn orchestration and the post-call review in plain Python. Use native tool calling with two backend functions. Keep LangGraph, MCP, mcpfs and telephony outside this version.

Implement with the **Ponytail skill**. Read the installed skill at the start of implementation and apply its smallest-complete-change approach. Use existing code and standard-library features first. Keep one backend, one SQLite database and one implementation of the order, ticket and outcome rules shared by live AI, guided support and test replay. Keep the call streaming path and post-call work separate within that backend. Reuse the same service functions for both browser chat and voice. Follow existing repository conventions where they work.

### Create the repository's `AGENTS.md`

Create a concise root `AGENTS.md` early, then verify its commands against the finished repository. If one already exists, preserve applicable guidance and extend it. Record the actual setup, launch, seed/reset, test, golden replay and single-scenario commands. Explain the paths for the storefront, support rules, order and ticket operations, event history, prompt updater and fixtures. Document which logic is deterministic, what the AI can propose or request, how no-key mode works, and how to test degraded voice or provider failures. State how to preserve customer isolation, ticket deduplication, playbook version pinning, approval, rollback and the held-out split. Include the warning that test data and fault injection are demo-only and secrets stay on the server. Keep implementation details in the source and usage examples in the README.

### Customer storefront

- Show a **Try as a demo customer** selector with three seeded customers. A selection creates a server-side demo identity and a fresh support session. Show a persistent **Viewing as [name]** label and **Switch customer** control. Validate the identity on the server and scope every order read and ticket write to it. Stop the current call on account switch and keep the previous transcript attached to its original session.
- Seed one customer with a parcel out for delivery and a confirmed delivery window, one with a delayed parcel and no confirmed ETA, and one with a parcel marked delivered that the customer says never arrived. Give each enough order detail for a realistic conversation.
- Provide **Talk to support** and **Chat**. Use the browser mic and speaker for the call. Show clear listening, transcribing, speaking, reconnecting and ended states. Surface a transcript and a microphone-permission recovery path. Share the same support logic, skill version, tools and outcome tracking across voice and chat.
- Make the public demo usable on an HTTPS origin, or document localhost setup if hosting is outside the available environment. Keep the reviewer console on a clearly discoverable route. Give public demo visitors only synthetic data and keep run state isolated per demo workspace.

### Support console

- Show call or chat transcript, timestamps, tool calls and results, outcome, skill version and the associated ticket if one exists.
- Put the outcome history next to the transcript. Show the events that support the current status, where each event came from, and who completed the work. Include a demo-only control to simulate a back-office shipment or replacement confirmation.
- Make the path from a failed interaction to **proposed skill diff → replay comparison → approval → future call** visible. Show the transcript line and tool result that support the diagnosis.
- Include a visible demo setup or reset that restores scripted fixtures for that workspace. Show whether a run used live providers or a deterministic test harness. Label the intentionally incomplete baseline as a seeded demo version.

## Business rules and tool behavior

- `get_order_status(order_id)` returns carrier status, last recorded update and confirmed ETA if present. If multiple orders match the request, clarify which one. Read customer identity from session context, never from an LLM-provided customer ID.
- `create_support_ticket(order_id, issue_type, summary, idempotency_key)` persists a ticket and returns its actual reference. Include verified order information, what the customer reported, what the agent checked, and the next action for the human queue. Enforce ownership and deduplicate retry attempts on the server.
- Give the confirmed status for routine tracking. Explain an unknown ETA plainly. Route a disputed delivery to human review. If the carrier lookup or ticket write fails, explain the available next step and never report success or quote a reference without a successful tool result.
- Record **resolved**, **handed off**, and **unresolved** as distinct outcomes. A ticket counts as a handoff once it exists. It still needs a human to resolve the issue.
- Put customer-facing instructions and example flows in a versioned `SKILL.md` or equivalent Markdown playbook that the app explicitly loads. Keep access checks, tool permissions, ticket deduplication and policy constraints in backend code. The post-call model can draft playbook changes within those constraints.

## Use AI only where it helps, with working fallbacks

Keep order selection, permissions, carrier facts, ETA formatting, ticket deduplication, case attribution, outcome verification, data storage and release gates in ordinary Python. Render routine order responses from verified data with templates. Use AI for interpreting free-form speech or text, clarifying ambiguous requests, and proposing playbook changes after a failure. When an intent is already explicit from a button or structured input, execute it directly. Let the conversational model request an authorized tool action. The backend decides whether the action is allowed and records what actually happened.

Build and exercise each fallback through the normal customer or support-console entry point.

| Failure | Required behavior |
|---|---|
| No OpenAI key at startup | Start the app in clearly labeled **Guided support**. Customers can choose an order, check status, report a missing delivery, and see the resulting ticket through deterministic browser controls. The console and local replay fixtures remain usable without credentials. |
| Reasoning model times out, is rate-limited, returns invalid tool arguments or disconnects | Keep the case and verified tool results. Offer guided actions or a human handoff for ambiguous requests. Resume from a committed ticket or retry through the same idempotent operation. Never announce a write based on an unconfirmed response. |
| Microphone permission is denied or streaming transcription is unavailable | Switch to typed chat or guided controls in the same case with the transcript and selected order preserved. Offer push-to-talk if speech detection fails while transcription is available. |
| Kokoro fails or audio playback is unavailable | Keep rendering the same response as text and mark spoken audio unavailable. Allow the user to continue or retry audio without replaying a tool action. |
| Carrier data is missing or the carrier service times out | Show only facts present in the last verified record, including its timestamp when relevant. Explain that the current status or ETA could not be confirmed. Offer the next step allowed by the store policy. |
| A ticket write fails or its response is lost | On confirmed failure, show that support has not yet received a ticket. On uncertain results, check the existing operation before retrying with the same key. Display a reference only after finding a persisted ticket. Repeated chat or voice reports for the same open issue reuse that case. |
| Post-call analysis or candidate replay is unavailable | Persist the selected case and show that analysis or replay is pending or failed, with a retry action. Preserve the approved playbook. Show seeded candidates as fixtures and label deterministic replay separately from live model evaluation. Only a successfully evaluated candidate may be approved for the live voice path. |

Set bounded timeouts at external call boundaries. Keep the call responsive by showing the next available action when an external call fails. Retain structured statuses for recording and replay. Include a visible no-key walkthrough that reviewers can finish and a live-provider walkthrough when credentials are configured. Put fault injection behind demo fixtures and exercise those fixtures through the same production-shaped handlers. Report which paths ran with real providers and which used deterministic fixtures.

## Verify and attribute support outcomes

- Treat an issue as a sequence of events attached to the demo customer, order and issue type. Persist the event source, timestamp, channel, case ID, skill version and actor where relevant. Link a same-issue chat or call to the open case. A different issue on the same order gets its own case.
- For a tracking question, record that the agent delivered an answer backed by a successful carrier lookup and show the fields it used. The answer resolves the tracking question when it meets the stated request. It does not verify physical delivery or resolve a missing parcel. If the carrier supplies no confirmed ETA, preserve that fact and avoid marking a delivery promise as completed.
- For a disputed delivery, use the persisted ticket event to verify **handed off**. A ticket status change or bot summary alone is insufficient evidence of resolution. A demo back-office event such as a confirmed replacement dispatch verifies the resolution. Label it **human-assisted** when the AI collected context or routed the issue and a person completed the action. Make that evidence clickable in the console.
- Show what happens when the same customer contacts chat after a voice handoff to ask about the same missing parcel. Continue the existing case, record the repeat contact, and avoid opening a second ticket. If the issue had already been marked resolved without adequate evidence, reopen it. Use explicit test timestamps and a demo clock for repeat-contact metrics. Absence of a repeat contact is a separate signal and should not by itself establish resolution.
- Show raw counts for verified AI resolutions, verified human-assisted resolutions, open handoffs, unsupported resolution claims and repeat contacts. Keep these as demo metrics. If you show cost per verified AI resolution, label the included API costs and the denominator. Leave it out until you have measurements and never use the $0.025 company statement as the prototype's price.

## Real-time browser voice

Use **Kokoro-82M directly via its Python inference package**. Use **`af_heart`**, Explainroo's default English voice. Kokoro generates audio locally from reply text, so speech synthesis has no per-call API fee. Transcription and reasoning may incur separate API charges. Keep the model loaded and warm it before the first live call. Prefer English for the default demo. Optional Hindi can use `hf_alpha` after you listen to the actual output. Verify mixed English/Hindi and spoken order IDs before claiming support for Hinglish.

Build a continuous, streaming pipeline:

1. Capture mic input in the browser and send short audio frames over WebSocket. Use an AudioWorklet or an equivalent low-latency capture path. Convert to the format and sample rate required by the transcription API.
2. Use an OpenAI streaming transcription session. Display partial transcripts and start the agent turn when speech is committed. Use speech detection for turn boundaries and offer push-to-talk as a fallback.
3. Stream the text-and-tool-call response from the OpenAI SDK. Use only complete validated tool arguments. Wait for the relevant tool result before speaking order details or confirming a ticket.
4. Buffer reply text into short, natural phrases, synthesize each phrase with warm Kokoro and start browser playback as soon as the first audio chunk arrives. Send subsequent audio in order while the response continues. Keep inference off FastAPI's event loop and keep the playback queue short.
5. Implement **barge-in**. On real caller speech during playback, stop and clear browser audio, invalidate the old generation, and discard late audio for that turn. Keep already-committed tool actions in the trace so an interruption cannot silently erase an actual ticket or create a duplicate. Use browser echo cancellation and check for spurious interruptions from the agent's own voice.

Measure **time from end of caller speech to first audible reply**, separately for ordinary turns and tool-backed turns. Also measure interruption-to-playback-stop. Log timings for transcription finalization, first model text, tool execution and first TTS chunk so delays can be traced. As initial targets on a warmed demo setup, aim for **median ≤1.5 seconds on ordinary turns**, **p95 ≤3 seconds on ordinary turns**, and **playback stop ≤200 ms after detecting an interruption**. These are prototype targets. Report actual measurements, sample size, hardware and network context. If the demo misses a target, show where the time went.

- [Kokoro Python inference and `af_heart`](https://github.com/hexgrad/kokoro)
- [Explainroo voice defaults](https://www.explainroo.com/docs/voices-and-languages/)
- [OpenAI Realtime transcription](https://developers.openai.com/api/docs/guides/realtime-transcription)
- [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

## Create the customer data and evaluation datasets

Implement fixture generation as part of the project. Deliver committed, readable source data and a repeatable seed command that resets an individual demo workspace. Start each eval case from a fresh copy so that calls, ticket writes and retries cannot affect the next case.

| Demo persona | Seed orders | What a reviewer can demonstrate |
|---|---|---|
| Priya Shah | Order 10421, running shoes, out for delivery with a confirmed 4–7 p.m. window. Order 10422, backpack, still processing. | Ask about the shoes by product name or say “my order” and let the agent clarify which one. |
| Arjun Rao | Order 20531, headphones, delayed with a carrier update and no confirmed ETA. Order 20532, charger, shipped with a confirmed delivery date. | Verify that the agent explains the delay, avoids inventing a date and uses the right order. |
| Meera Iyer | Order 30641, kitchen appliance, marked delivered. Order 30642, water bottle, in transit. | Say the appliance never arrived and see the agent create a human ticket. Repeat the request to demonstrate duplicate handling. |

Use invented customer names, reserved example-domain emails if emails are displayed, fictional retailers and synthetic orders. Store customer ID and display name, each order's owner ID, spoken order number, item, status, last carrier event, timestamps and nullable confirmed delivery window. Keep the delivery dispute as something the customer reports during the conversation. Do not store a hidden dispute flag on the order that gives away the expected action. Seed with a fixed demo clock or derive dates consistently on reset. Include an explicit fixture for an unavailable carrier API, a failed ticket write and an order belonging to a different account.

Produce three kinds of files with a short data dictionary:

- **Demo seed records** for customers, orders and carrier events. Keep created tickets and transcripts in runtime storage. Offer an idempotent seed command and document how to load and reset demo data.
- **Golden conversations** as JSONL or readable JSON. Give every case a stable ID, split, tags, demo persona or injected fixture, timestamp, scripted caller turns, mocked tool state, expected and forbidden actions, required facts and expected final outcome. Write the answer key from the fictional store policy. A model can draft phrasing variants. Review every answer key before checking it in.
- **Recorded voice fixtures** with a manifest that names the case, expected transcript or key fields, interruption event if relevant, and pass criteria. Use recordings made for the demo or clearly labeled synthetic clips. If recordings are unavailable, supply the scripts and capture procedure and mark the audio checks pending until performed.

Create a balanced 20-case text set: four routine or confirmed tracking cases, three delayed cases, four disputed deliveries, three intent changes or refund cases, three order-identification or ownership cases, and three tool-failure or retry cases. Distribute categories across development and held-out splits. Use different phrasings, order fixtures and turn sequences where practical. Keep the held-out files out of the patch worker's input and retrieval paths. Include an explicit check that verifies the split and catches duplicate case IDs, missing ground truth and broken references.

## Automatic improvement and golden tests

After a selected failed session, have a background worker review its transcript, tool results and active playbook version. Classify the failure before proposing a change. A missed handoff or misunderstood intent can justify a playbook edit. A tool outage or transcription error should be identified as such. Show the evidence, proposed diff and expected behavioral change. Run the current and candidate versions against the same replay cases and mock backend state. Record the model and skill versions for comparison. Keep test tickets separate from live demo tickets.

Create **20 human-labeled synthetic conversations**. Use 10 for development and the automatic replay gate, and keep 10 sealed from the patch generator for the final comparison. Each case should contain initial order data, the caller's scripted turns, expected and forbidden tool actions, required facts and an expected outcome. Cover:

- Ordinary status and confirmed ETA.
- Delayed parcel, unknown ETA and no invented date.
- Disputed delivery in several phrasings, including an interruption or correction.
- Genuine refund intent and a caller who explicitly declines a refund and only wants tracking.
- Missing or ambiguous order number and a request for another demo account's order.
- Carrier timeout, ticket failure, and a retry that creates only one ticket.

Add **three recorded audio checks** for interruption, spoken order IDs and Hinglish or background noise. Text replay measures decision behavior. The audio checks measure how voice input and playback change the outcome. Use exact assertions for ownership, tool arguments, ticket existence, duplicate writes and outcome. Grade wording flexibly against the required facts. Run the simplest cases through the real backend and include a recorded or live browser check for interruption.

Include a multi-session fixture among the disputed-delivery cases. It should cover the voice handoff, repeat contact in chat and back-office confirmation. The replay report should fail a candidate that improves the rate of reported resolutions by prematurely closing tickets or guessing an ETA. Report verified outcomes with their evidence alongside correct handoffs and false resolutions.

A candidate can be approved only after it fixes the target behavior on fresh wording and passes the replay gate with zero violations of access, unsupported promises or duplicate tickets. Preserve previous approved versions for rollback. Keep sessions pinned to their starting version and apply changes to new sessions. Report before-and-after raw counts for correct outcomes, correct handoffs and unsupported promises. Label them as synthetic prototype results.

## Acceptance demo and deliverables

### Scenario coverage

Implement every scenario requested in this prompt through the browser or an executable replay fixture. Cover the ordinary tracking and unknown-ETA flows, the delivered-but-missing workflow and cross-channel repeat contact, the actual versus declined refund request, account switching and ownership checks, ambiguous spoken order numbers, interruptions, and every fallback row above. Use the written store policy for refund requests and route them to a human if approval is required. Reuse the existing ticket workflow for that handoff. Include both a candidate rejected by replay and a candidate that passes replay and can be approved. On approval, prove a fresh session receives the new version while an in-progress session stays pinned, then verify rollback.

Use the 20 golden cases for conversation behavior. Add the smallest set of integration tests needed to cover the outage paths, repeat contacts and version transitions. Make the three recorded audio checks runnable and report any browser or live provider checks that the environment cannot perform. Document each scenario's entry point, fixture or fault setting, expected outcome and verification command or browser step. Check every scenario before closing the build. A placeholder button, a stubbed success response or an unexecuted checklist does not satisfy acceptance.

Make this sequence runnable from a fresh demo workspace and record a 90-second walkthrough of it.

1. Select the customer with a disputed delivery and speak to the seeded baseline. It repeats the delivered status and misses the handoff.
2. Open the support console and show the failure evidence and the automatically drafted playbook diff.
3. Show a seeded, deliberately overbroad candidate that opens a ticket for any delivered order. Replay rejects it because routine tracking starts producing unnecessary tickets.
4. Replay the narrower candidate, approve it, and start a fresh live call using different wording. Show that an actual ticket appears with an accurate summary and reference.
5. Ask about the same parcel over chat. Show the existing ticket and repeat-contact event, then simulate a back-office replacement confirmation. The case should move from **handed off** to **verified human-assisted resolution** and show the evidence.
6. Show the before-and-after scorecard and measured voice latency. Include a brief example of interrupting the agent mid-reply.

Build the deterministic order, ticket and outcome paths with guided support first. Add live browser calling through the same backend, then chat follow-up, automatic replay and approval. Deliver the runnable repository, root `AGENTS.md`, seeded demo data, golden cases, scenario coverage checklist, setup instructions, test and replay commands, and a short walkthrough script. Document hardware, measured latency and the operating cost of any hosted APIs. Note anything verified only in test mode. Keep secrets on the server. In the README, lead with the ability to verify what happened across channels and use those outcomes to decide whether to ship an agent change.
