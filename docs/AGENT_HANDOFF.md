# Agent reproduction and maintenance handoff

This document lets another maintainer or coding agent reproduce the authentication
fix and its offline validation without seeing a real account configuration.

## Safety boundary

The default workflow is offline. Do not read `~/.config/pku-auto-reservation`,
`config.yaml`, logs, numeric `.txt` files, browser cookies, screenshots or HAR files.
Do not make an IAAA or reservation request unless the account owner explicitly
authorizes that exact online action.

Never use normal `main.py` execution as a smoke test: once a configured appointment
is open, it can save and submit a real reservation.

## Reproduce the environment

From the repository root:

```bash
git status --short
uv --version
uv sync --locked
uv run --locked python --version
```

The project declares Python 3.13 or newer in `pyproject.toml`; `uv.lock` is the
dependency source of truth. Do not regenerate the lock file unless dependencies are
intentionally changed.

After dependencies have been synced, run the offline gate:

```bash
PYTHONDONTWRITEBYTECODE=1 \
uv run --offline --locked python -m unittest discover -s tests -v

uv run --offline --locked python -m py_compile \
  main.py session.py server.py tests/test_auth.py tests/test_config_sample.py

uv lock --check
git diff --check
```

The tests mock all HTTP used by the authentication/reservation cases. They verify:

- `secret` login sends a freshly generated six-digit value as `otpCode`;
- the misspelled legacy field `optCode` is absent;
- `shortcut` login leaves `otpCode` empty and does not generate local TOTP;
- missing `totp_secret` fails before network access;
- reservation codes remain strings so a leading zero is preserved;
- manual mode has a defined student ID; and
- the committed YAML sample is inert and contains obvious placeholders.

## Root cause and authentication chain

The original login payload always sent an empty `optCode`. The current IAAA form
expects `otpCode`; in `secret` mode it must be generated immediately before the
authentication POST so it is not cached near expiry.

The login sequence is:

1. `POST https://iaaa.pku.edu.cn/iaaa/oauthlogin.do`
2. `GET https://portal.pku.edu.cn/portal2017/ssoLogin.do`
3. `GET https://portal.pku.edu.cn/portal2017/util/appSysRedir.do`
4. `GET https://simso.pku.edu.cn/ssapi/simsoLogin`
5. `GET https://simso.pku.edu.cn/ssapi/stuaffair/epiApply/getJrsqxx`

The first request contains `userName`, `appid`, `password`, `redirUrl`, `randCode`,
`smsCode`, `otpCode` and `remTrustChk`. Never log the payload or returned tokens.

## Pages and mode-specific API bases

| Mode | Page | API base |
|---|---|---|
| 燕园 | `/pages/sadEpiVisitorAppt.html` | `/ssapi/stuaffair/epiVisitorAppt` |
| 新燕园 | `/pages/bwbCpVisitorAppt.html` | `/ssapi/bwb/cpVisitorAppt` |
| 燕东新园 | `/pages/bwbYdxyVisitorAppt.html` | `/ssapi/bwb/ydxyVisitorAppt` |

For each base, the program uses this order:

| Operation | Method/path | Classification |
|---|---|---|
| Check date | `GET <base>/checkSqrq` | low-frequency read |
| Save draft | `POST <base>/saveSqxx` | real write |
| Start verification | `GET <base>/sendEcyzCode` | state-changing GET |
| Submit | `GET <base>/submitSqxx` | real write via GET |

Do not classify an endpoint as safe only from its HTTP method.

The submitted form fields are `lxdh`, `yyrq`, `yyxm`, `yysj`, `yysy`, `byyrxm`,
`byyrzjh` and `byyrlxdh`. Treat all identity/contact fields as sensitive.

## Optional online layers

### Layer 1: one login check

Only after explicit account-owner authorization:

```bash
uv run --locked python main.py \
  -f "$HOME/.config/pku-auto-reservation/config.yaml" \
  --check-login
```

This performs one IAAA/Portal/simso authentication and then exits. It does not call
`saveSqxx`, `sendEcyzCode` or `submitSqxx`. Do not wrap it in a loop or run parallel
instances. On an OTP error, verify token binding and system time before another
attempt. On a rate-limit response, stop instead of probing repeatedly.

### Layer 2: real reservation

Normal execution is a production action, not a test:

```bash
uv run --locked python main.py \
  -f "$HOME/.config/pku-auto-reservation/config.yaml"
```

Before authorizing it, verify that the account owner supplied one lawful appointment,
all visitor data is accurate and authorized, Bark is intentionally configured, and
no other instance is running. Multi-visitor submission is not transactional.

If `saveSqxx` succeeds and anything later times out, record the outcome as possibly
written. If `submitSqxx` was sent and the response is lost, record it as ambiguous.
In either case, inspect the official page/App before any further run. Never infer
failure only from missing terminal output.

## Private configuration

Use `config-sample.yaml` only as a template. Copy it outside the repository, set
directory mode `700` and file mode `600`, and fill the private copy. The application
does not expand `${ENV_VAR}` syntax inside YAML, so do not document environment
placeholders as if they worked.

## Known follow-up work

1. Add explicit HTTP timeouts and zero automatic retries for write endpoints.
2. Add a dry-run that guarantees zero external requests.
3. Add a process lock, durable idempotency key and explicit
   `draft/submitted/ambiguous/confirmed` state model.
4. Redact student IDs and visitor names from logs and notifications.
5. Harden or replace `server.py` before exposing it outside localhost.
6. Add mocked tests for full call order, partial multi-visitor success and ambiguous
   submission handling.

Before publishing changes, stage explicit paths only and scan the staged diff for
passwords, TOTP seeds, tokens, student IDs, phone/document numbers, OTPs and raw
session material. Never stage ignored logs or private YAML with `git add -f`.
