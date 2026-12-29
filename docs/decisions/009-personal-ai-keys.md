# ADR 009: Personal per-user AI keys instead of a required server key

**Status:** Accepted

## Context
The product must work with no model provider configured and should not make an operator pay for or hold every user's model access. Users already have accounts with Claude, OpenAI, Gemini, OpenRouter, or a local Ollama server.

## Decision
- Each user stores their own provider key under Settings → AI keys (`/v1/me/ai-keys`, table `user_ai_keys`, migration 0002). One key per user and provider, one active at a time.
- Keys are encrypted at rest with the same Fernet/HKDF scheme as data-source passwords, never returned (only a four-character hint), never put in prompts, and redacted in logs.
- When a run starts for a user, the gateway uses that user's active key for every model call in that run, whichever workspace they are in. Otherwise it falls back to the optional deployment-wide provider, then to no-model mode.
- Gemini, Groq, OpenRouter and Ollama use the OpenAI wire format through one adapter. The adapter sends `max_completion_tokens` only to `api.openai.com` and `api.groq.com`.
- Ollama needs an address. It must be http(s) with no embedded credentials and must not resolve to link-local, unspecified or multicast addresses. `NEXUS_AI_ALLOW_CUSTOM_BASE_URLS=false` disables custom addresses.
- Embeddings keep using the server setting, so retrieval stays consistent across users.

## Consequences
- Only Anthropic models have built-in prices. Other providers are metered for tokens at $0, so workspace budgets don't limit them.
- Cost and quota for a user's key are the user's own provider's, not the workspace's.
- The address check runs when a key is saved. A hostname that later resolves elsewhere is not caught (DNS rebinding), which is accepted for now and listed as a limitation.
- The `personal_ai_keys` feature switch hides the screen but does not delete saved keys.
