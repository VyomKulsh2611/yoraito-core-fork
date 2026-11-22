# Configuration

Core reads configuration from the process environment. It does **not** read a `.env` file on its
own. That is deliberate: a library should not decide how an application loads secrets.

In development, copy `.env.example` to `.env` and load it in the application or CLI. In production,
use the platform's secret store or the OS keychain. Never commit a filled `.env`.

## Variables

| Variable | Required | Default | Used by | Notes |
|---|---|---|---|---|
| `YORAITO_HOME` | No | `~/.yoraito` (`%USERPROFILE%\.yoraito`) | `yoraito_core.paths` | Root for every tool's data. One tool's sync can be read by another without copying. |
| `YORAITO_LLM_PROVIDER` | No | `openai` | `LLM.from_env()` | `openai`, `openai-compatible`, `anthropic`, `ollama`. |
| `YORAITO_LLM_MODEL` | Yes for LLM use | none | `LLM.from_env()` | Provider model name. |
| `YORAITO_LLM_BASE_URL` | No | provider default | `LLM.from_env()` | For Ollama, LiteLLM, vLLM, OpenRouter or a proxy. |
| `YORAITO_LLM_API_KEY` | No | none | `LLM.from_env()` | Prefer the keychain for a desktop app. |
| `OPENAI_API_KEY` | No | none | `LLM.from_env()` fallback | Used only when `YORAITO_LLM_API_KEY` is empty. |
| `ANTHROPIC_API_KEY` | No | none | `LLM.from_env()` fallback | Same. |
| `YORAITO_DATA_KEY` | No | none | `EnvKeyProvider` | Base64 of 32 bytes. AES-256-GCM envelope encryption. |
| `YORAITO_EVIDENCE_KEY` | No | none | generated `verify.py` | Hex key. Set it only to check a signed pack. |
| `YORAITO_TALLY_COMPANY` | No | none | Tally MCP pack | The open company in TallyPrime. |
| `YORAITO_TALLY_HOST` | No | `http://localhost` | Tally MCP pack | TallyPrime XML endpoint. |
| `YORAITO_TALLY_PORT` | No | `9000` | Tally MCP pack | |
| `INTUIT_CLIENT_ID` | Yes for exchange | none | `deploy/exchange` | QuickBooks hosted login. |
| `INTUIT_CLIENT_SECRET` | Yes for exchange | none | `deploy/exchange` | Server-side only. |
| `EXCHANGE_PUBLIC_URL` | Yes for exchange | none | `deploy/exchange` | The exchange's public URL. |

The model prefix is configurable. `LLM.from_env("ACME")` reads `ACME_LLM_PROVIDER`,
`ACME_LLM_MODEL`, `ACME_LLM_BASE_URL` and `ACME_LLM_API_KEY`, so two applications on one machine do
not share a provider by accident.

## Secrets

- Prefer the OS keychain (`yoraito_core.secretstore`) in a desktop app. Environment variables are
  for servers, CI and containers.
- If you must use a file, keep it at mode `600` and outside the repository.
- Never pass a key on a command line. It is visible in the process list.
- Never log a key. `yoraito_core.redact` covers the common shapes, but do not rely on it alone.
- Rotate a key by writing a new one and re-encrypting. `EnvelopeCipher` records the key id in every
  envelope, so old data stays readable while the new key is rolled out.

## What is not an environment variable

These are settings, not secrets in a file:

- **PyPI publishing** uses trusted publishing: an OIDC publisher on PyPI plus a GitHub environment
  named `pypi`. No token is stored. If you cannot use OIDC, `PYPI_API_TOKEN` is a GitHub secret.
- **npm publishing** uses `NPM_TOKEN` in GitHub secrets.
- **Repository visibility** is a GitHub setting.
- **Windows and macOS code signing** uses a certificate in the CI secret store.

## Validation

`LLM.from_env()` raises when no model is configured. `EnvKeyProvider` raises when the key is absent,
not base64, or not 32 bytes. `StaticKeyProvider` validates every key at construction, so a bad key
fails at start-up, not at the first request.
