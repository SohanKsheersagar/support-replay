# Fixture data

- `seed.json` contains synthetic customers and orders. An order's `id` is its spoken reference, `customer_id` is its owner, `last_event` and `updated_at` are the last carrier scan, and a null `eta` means the carrier has no confirmed delivery estimate.
- The golden files share a schema. A case defines its ID, split, policy category, starting customer and expected ticket count. Each step defines a caller message, optional channel/fault/selected order, expected tool names in order, forbidden tools, verified facts and expected outcome. `issue` is the ticket argument. A back-office step verifies a replacement. `new_session` switches to a fresh session in the same workspace and `reuse` requires the existing reference.
- Each case starts from a fresh copy of the seed database. Replay assigns explicit timestamps starting at 2026-12-12 10:00 UTC, with one hour between steps. No live tickets or customer inputs enter the fixture database.
- Use development cases to iterate and gate approval. The held-out file is committed for reproducibility and is excluded from patch inputs and development runs.
