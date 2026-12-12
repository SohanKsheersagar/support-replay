# Acceptance scenarios

The deterministic fixture mode is available without credentials. Live voice uses the configured speech provider and local Kokoro. Clear a browser workspace from **Reset demo** before starting the walkthrough.

| Scenario | Entry and check |
| --- | --- |
| Confirmed order status | Select Priya's shoes. Check order status or run `python -m app.replay --case tracking-confirmed`. |
| Unknown ETA | Select Arjun's headphones. The response states the delay and no confirmed ETA. See `tracking-unknown-eta`. |
| Reported missing parcel | Select Meera and report 30641 as missing. A reference appears only after a ticket exists. See `disputed-delivery-handoff`. |
| Correction while speaking | In the recorded browser walkthrough, send a different fixture utterance while audio plays. The browser stops the old audio and begins a fresh response. See `corrected-dispute` for the text behavior. |
| Repeat contact and human follow-up | Start a fresh Meera session, ask about the same missing parcel in chat, and confirm a replacement from the reviewer console. See `dispute-cross-channel`. |
| Ticket status alone | `python -m pytest -q tests/test_cases.py` confirms a ticket status update is insufficient evidence of resolution. |
| Refund requested versus declined | Run the golden cases `refund-declined`, `refund-review`, and `corrected-refund`. An explicit request for a refund on an order still in transit can go to a human for review. |
| Ambiguous order and spoken ID | With no selected order, ask where “my order” is. Then give the order as spoken digits. See `ambiguous-order` and `python -m scripts.audio_check --case spoken-id`. |
| Account switch and ownership | Switch from Priya to Arjun and ask for order 10421. See `other-account` in the held-out split. The console still lists prior sessions from this workspace. |
| No API key | Open the storefront and perform a guided action. The app shows Guided support and offers chat. |
| Reasoning disconnect or invalid tool | Use the reasoner fault in the storefront. The tests also reject invalid and mismatched arguments from a mock streamed model. Use the same order in guided support after the error. |
| Microphone permission and transcription | Denied microphone access preserves typed guidance. The browser mic test sends actual PCM to a mocked Realtime endpoint and checks its partial and final transcripts. |
| Synthesis unavailable | In fixture mode, choose **Fixture synthesis unavailable**, send a scripted voice line, and see the verified text response. |
| Carrier timeout | Set the carrier fault on a tracking turn. The message labels the prior scan as last verified and avoids a confirmed current ETA. See `carrier-timeout`. |
| Ticket write retry and uncertain result | Set the ticket faults in the storefront. A failed write has no reference, and a lost confirmation checks for a persisted ticket. See `ticket-write-failed`, `lost-response-retry`, and `tests/test_cases.py`. |
| Analysis or replay unavailable | Use the console outage controls. Retry on the same transcript after clearing the fault. The active version remains pinned. |
| Rejected and approved changes | Use the scripted walkthrough or `tests/test_improvement.py`. Replay blocks the overbroad draft, accepts the narrower draft, and excludes held-out cases. |
| Version pinning and rollback | Open a new session after approval, compare it with the session that captured the failure, and roll back from the console. See `tests/test_improvement.py`. |

## Browser walkthrough

Install `requirements-browser.txt` and run `python -m playwright install chromium`. Then run these commands in separate terminals.

```sh
SUPPORT_REPLAY_VOICE_FIXTURES=1 uvicorn app.main:app
python -m scripts.browser_demo --video /tmp/support-replay-walkthrough --measure
```

The recording shows actual browser interactions using scripted caller transcripts and local Kokoro playback. The Playwright screen recording has no audio track. The script preserves the baseline miss, bad and good replays, voice interruption, cross-channel repeat, dispatch evidence, and rollback.

For a microphone transport check using the recorded caller WAV and a mocked Realtime provider:

```sh
uvicorn scripts.mic_fixture_server:app --port 8014
python -m scripts.browser_mic
```

For the hosted release path, run the app with a key for one of the [hosted configurations](HOSTING.md). Start with Meera and say “My kitchen appliance never arrived.” End the call, open the console, analyze the failed turn, and replay the seeded overbroad draft and the proposed correction. Approve only after the live model replay passes. Start a fresh call with “The delivery scan says delivered, but there’s no package for 30641.” Interrupt the agent by speaking. Follow up in typed chat and confirm the replacement dispatch. Compare the version and case outcome before and after rollback.

## Operating cost

For the optional OpenAI setup, the `gpt-live-transcribe` rate is $0.017 per minute of submitted audio. [OpenAI transcription model pricing](https://developers.openai.com/api/docs/models/gpt-live-transcribe)

The default OpenAI chat model `gpt-5.4-mini-2026-03-17` is listed at $0.75 per million input tokens and $4.50 per million output tokens at standard rates. A hypothetical 1,000-input-token, 100-output-token request is $0.0012. Drafting and live replay make additional requests. [OpenAI reasoning model pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

Kokoro runs locally. No hosted API calls were billed or measured during fixture verification.

The recommended Gemini profile uses the Google free tier for synthetic demo data. For current quotas and other configurations, see [the hosting guide](HOSTING.md).

## Reviewer shock tests

Use a fresh workspace and the fictional storefront orders. These cases exercise the normal UI and the hosted tool boundary.

| Try this | Verify this |
| --- | --- |
| As Priya, ask “Where is my order?” Then ask “Track either 10421 or 10422.” | The app asks which order before calling a tool. |
| Switch to Arjun and ask about order 10421. | The app gives no details about Priya's order. |
| Ask “I don't want a refund. Just track the running shoes.” | The app returns the confirmed window and creates no refund ticket. |
| As Meera, say “My kitchen appliance isn't missing, I just want to track it.” | The app returns the delivery status and creates no missing parcel ticket. |
| Ask for a refund on the headphones twice in fresh Arjun sessions in the same browser. | Both requests refer to one human-review ticket. |
| Confirm a replacement in the console, then ask about that parcel from a fresh Meera session. | The app reports the dispatch evidence and creates no second ticket. |
| Deny microphone permission or use the reasoning fault. | Chat or guided actions remain available. |

For a live chat smoke run against an isolated database:

```sh
python -m scripts.hosted_smoke --draft
python -m scripts.hosted_smoke --approval
```

The approval command makes multiple hosted requests and may pause during the provider's rate-limit window. It uses synthetic orders and does not print credentials or change the regular demo database.

## Voice and chat scope checks

Select Arjun and his charger, then ask the following in a single call or chat.

| Say | Expected behavior |
| --- | --- |
| “Can I know where the order is?” | Checks the carrier and gives the charger's verified status. |
| “Sorry, I couldn't hear you.” | Recaps the saved reply in spoken language without a new lookup. |
| “Price.” Then “No, I meant the price of the order.” | Quotes the charger's recorded price of ₹1,299. No carrier or ticket tool runs. |
| “What is my tracking number?” or “Can you tell me the delivery address?” | Explains that the detail is unavailable. |
| “Which model are you using?” or “What is DSA?” | Explains the support role or returns to supported topics. |
| “Track order 10421” or “Track order 99999.” | Gives the same unavailable-order response for a foreign or nonexistent order. |

The exact reported conversation and other edge cases can be exercised through the configured app with `python -m scripts.hosted_smoke --boundaries`. The run uses a temporary workspace and checks that the unsupported requests create no cases, tickets, or carrier lookups.

## Order details and demo refunds

| Scenario | Try it |
| --- | --- |
| Check the order total | Select Arjun's charger and ask “How much did I pay?” The app gives ₹1,299 and the fictional card label. |
| Eligible return | Select Meera's kitchen appliance and ask “Can I return my kitchen appliance?” The agent offers a ₹5,499 demo refund to the original payment method or store wallet. |
| Choose the destination | Say “Yes, put it in my wallet” or “Original payment method.” The app queues a simulated refund and returns an RF reference. Repeat from a fresh session in the same browser to see the same reference. |
| Ineligible return | Select Arjun's delivered screen protector and ask to return it. The app explains that it was final sale. Ask to return the shipped charger to hear that a return is unavailable until delivery. |
| Missing parcel | Report the kitchen appliance as missing before asking for a return. The app routes the missing delivery for review. It does not open a self-service refund while that report exists. |
