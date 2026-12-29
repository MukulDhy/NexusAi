# Decision 004: Provider-neutral structured outputs validated by Pydantic

The planner, SQL writer, graders and report planner request JSON matching a Pydantic schema embedded in the prompt. The gateway validates the response and retries once with the validation error when it fails. Harmless slips (an empty optional field, one value where a list belongs) are tidied first, and after a second bad reply invalid optional details are left out if everything required is valid. Provider-specific tool-calling or structured-output features are not required.

**Why:** the model provider is pluggable (Anthropic, OpenAI, any OpenAI-compatible server). One contract works across all of them, and validation happens in our code, so a malformed plan can never drive execution. Authorization decisions are never taken from model output.

**Cost:** slightly more retries than native constrained decoding. Native structured outputs can be added per adapter later without changing callers.
