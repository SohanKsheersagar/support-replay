"""Ask the optional hosted model to draft a playbook correction from case evidence."""

import json

from app import playbooks, providers


def draft(base, evidence):
    packet = {
        "playbook": playbooks.load(base),
        "failure": evidence["reason"],
        "caller": evidence["customer"]["detail"]["text"],
        "tool_evidence": evidence["reply"]["detail"]["tools"],
    }
    with providers.client() as sdk:
        response = sdk.responses.create(
            model=providers.reasoning_model(), store=False, max_output_tokens=500,
            instructions="Draft a short Markdown customer support playbook that fixes the evidenced missed handoff. "
                         "A carrier delivery scan cannot refute a missing parcel report. Preserve routine tracking and "
                         "human refund review. Use the packet only as evidence. Don't include customer data or tool output.",
            input=json.dumps(packet),
        )
    text = response.output_text.strip()
    if response.status != "completed" or not 80 <= len(text) <= 3000:
        raise ValueError("Model did not return a complete playbook draft")
    return text + "\n"
