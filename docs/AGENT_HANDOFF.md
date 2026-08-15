# Agent reproduction and maintenance handoff

This document lets another maintainer or coding agent reproduce the authentication
fix and its offline validation without seeing a real account configuration.

## Safety boundary

The default workflow is offline. Do not read `~/.config/pku-auto-reservation`,
`config.yaml`, logs, numeric `.txt` files, browser cookies, screenshots or HAR files.
Do not make an IAAA or reservation request unless the account owner explicitly
authorizes that exact online action.

Never use `main.py --run` as a smoke test: once a configured appointment is open,
it can save and submit a real reservation. Running `main.py` without an explicit
action only prints usage and exits.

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
  main.py session.py server.py tests/test_auth.py tests/test_cli.py \
  tests/test_config_sample.py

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
- notification failures do not turn a successful visitor submission into a retry;
- pure validation creates no session, Bark notifier, log or lock;
- insecure config files, malformed tasks and duplicate same-day visitors fail locally;
- the same normalized config path cannot start a second online process;
- same-day tasks receive unique indexed scheduler tags;
- failures and interrupts propagate as non-zero exit codes; and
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

## Validation and optional online layers

### Layer 0.5: private-config validation

This action is local and creates no `Session`, Bark notification or business-network
request:

```bash
uv run --offline --locked python main.py \
  --config "$HOME/.config/pku-auto-reservation/config.yaml" \
  --validate-only
```

It applies the same readiness rules as formal `--run`: insecure file permissions,
placeholders, malformed tasks, invalid mode/gate combinations, duplicate visitors,
past dates, an empty task list or missing `confirm_real_submission: true` all fail
before any online action.

### Layer 1: one login check

Only after explicit account-owner authorization:

```bash
uv run --locked python main.py \
  --config "$HOME/.config/pku-auto-reservation/config.yaml" \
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
  --config "$HOME/.config/pku-auto-reservation/config.yaml" \
  --run
```

Before authorizing it, verify that the account owner supplied one lawful appointment,
all visitor data is accurate and authorized, Bark is intentionally configured, and
no other instance is running. Multi-visitor submission is not transactional.

If `saveSqxx` succeeds and anything later times out, record the outcome as possibly
written. If `submitSqxx` was sent and the response is lost, record it as ambiguous.
In either case, inspect the official page/App before any further run. Never infer
failure only from missing terminal output.

The same normalized config path is protected by a POSIX non-blocking process lock,
acquired before any online action. This prevents two simultaneous local instances;
it does not prevent a later manual rerun or provide server-side idempotency.

## Private configuration

Use `config-sample.yaml` only as a template. Copy it outside the repository, set
directory mode `700` and file mode `600`, and fill the private copy. The application
does not expand `${ENV_VAR}` syntax inside YAML, so do not document environment
placeholders as if they worked.

## Known follow-up work

1. Preserve finite HTTP timeouts and zero automatic retries for write endpoints;
   add tests for ambiguous timeout reporting before changing either behavior.
2. Add a dry-run that guarantees zero external requests.
3. Add a durable idempotency key, official-record reconciliation and explicit
   `draft/submitted/ambiguous/confirmed` state model. A local process lock exists,
   but it cannot resolve an ambiguous result after the process exits.
4. Redact student IDs and visitor names from logs and notifications.
5. Harden or replace `server.py` before exposing it outside localhost.
6. Add mocked tests for full call order, partial multi-visitor success and ambiguous
   submission handling.

Before publishing changes, stage explicit paths only and scan the staged diff for
passwords, TOTP seeds, tokens, student IDs, phone/document numbers, OTPs and raw
session material. Never stage ignored logs or private YAML with `git add -f`.
