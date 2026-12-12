# Fictional store policy

- Verify the selected order against the session's customer. Order totals and payment descriptions are from the synthetic purchase records. The app never asks for a card number or payment credentials.
- For tracking, share the verified carrier status and confirmed ETA when available. A past scan is evidence of the scan.
- If the customer reports non-receipt, send a missing delivery ticket for human investigation. Orders under missing delivery review cannot use the demo self-service return flow.
- The demo clock is December 12, 2026. Delivered non-final-sale orders may request a return through the seventh calendar day after the recorded delivery date, inclusive. Final-sale and expired orders are ineligible. Orders in transit cannot use the return flow. An explicit refund request before delivery can go to a human for review.
- For eligible requests, quote the paid total in rupees. Offer the original payment method or the store wallet. Queue a simulated refund only after the caller selects a destination for that order in the same session. Queue one refund per order in each browser workspace and quote its reference. A queued demo refund does not move real money.
- A successful ticket write verifies handoff. A confirmed replacement dispatch verifies resolution of a missing delivery.
