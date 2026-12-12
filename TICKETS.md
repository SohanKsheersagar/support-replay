# Support Replay tickets

For each ticket, record implementation and test results here. Commit and push the code, tests, and ticket update together after the checks pass.

| Ticket | Status | Scope and acceptance |
| --- | --- | --- |
| SR-01 | Done | Case continuity for guided support, typed chat, and voice input. Persist turns and tool evidence. Track repeat contacts. Verify human resolution from a back-office event. Exercise carrier failure and ticket write failure or lost response. |
| SR-02 | Done | Build the 20-case conversation corpus with 10 development and 10 held-out cases. Validate the split and fixtures. Exercise case behavior and isolate replay data. |
| SR-03 | In progress | Analyze a failed session, propose a versioned playbook diff, run replay asynchronously, gate approval, pin session versions, and verify rollback. Include passing and rejected candidates. |
| SR-04 | Open | Integrate OpenAI transcription and tool calling, warm local Kokoro, and implement browser voice streaming, push-to-talk, interruption, fallbacks, and timing. |
| SR-05 | Open | Add three runnable audio checks, the walkthrough, final scenario matrix, setup, and measured evidence. Record which scenarios ran with live providers and which used fixtures. |

The initial guided support foundation is published in commit `250a5bb`. It passed nine tests and three seed replay cases.

- **SR-01** — `python3 -m pytest -q` passed 13 tests. Three seed replays and browser JavaScript syntax checks passed. The voice-to-chat scenario called the shared voice turn handler with fixture input. Live browser voice is tracked in SR-04.
- **SR-02** — 16 pytest tests passed. Dataset validation, all 10 development cases, all 10 held-out cases, and the single cross-channel replay passed. Replay databases are scoped to the current execution so background comparisons can run alongside live traffic.
