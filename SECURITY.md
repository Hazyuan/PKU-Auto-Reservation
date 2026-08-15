# Security policy

This project handles university credentials and visitor identity data. Treat every
real configuration as sensitive, even when it is used only on a personal machine.

## Never commit or share

- IAAA username or password
- TOTP secret, six-digit OTP, SMS or WeChat verification code
- Bark key or any other notification token
- Portal/simso token, `sid`, cookie or raw HAR file
- student or visitor phone number, document number or full name
- `reservation.log`, numeric verification-code files, screenshots or terminal
  recordings containing any of the above

`totp_secret` is equivalent to the seed behind the mobile token. Anyone who has
both the account password and that seed may be able to authenticate as the user.

## Safe local configuration

Keep the real YAML outside the repository and limit its permissions:

```bash
mkdir -p "$HOME/.config/pku-auto-reservation"
chmod 700 "$HOME/.config/pku-auto-reservation"
cp config-sample.yaml "$HOME/.config/pku-auto-reservation/config.yaml"
chmod 600 "$HOME/.config/pku-auto-reservation/config.yaml"
```

Fill only the private copy. The committed sample is intentionally inert: automatic
mode is disabled, secrets are empty and the appointment list is empty.

## Safe debugging

Start with the mocked test suite. It does not require a real configuration:

```bash
uv run --offline --locked python -m unittest discover -s tests -v
```

`--check-login` is not an offline test. It performs one real authentication flow,
consumes a current TOTP in `secret` mode and may trigger account rate limits. It
must only be run once with the account owner's explicit authorization.

Normal `main.py` execution can call `saveSqxx`, `sendEcyzCode` and `submitSqxx`.
There is currently no dry-run or idempotency guard. After a save or an ambiguous
submit failure, inspect the official page/App before considering another run.

## Known hardening gaps

- HTTP calls do not yet have consistent timeouts or a write-operation retry policy.
- The scheduler has no durable idempotency key or process lock.
- `reservation.log` and notification text can contain a student ID or visitor name.
- `server.py` is a development example: its fixed authorization value, broad
  listener, file naming, and OTP logging/response behavior are not suitable for an
  untrusted network.
- Some inherited README assets may contain example identifiers or expired codes.
  Do not reuse them as fixtures or assume that an expired code is safe to publish.

## If a secret is exposed

Rotate first, then clean up the repository:

1. Change the IAAA password when it may have been exposed.
2. Unbind and rebind the mobile token to invalidate a leaked TOTP seed.
3. Regenerate a leaked Bark key or other notification token.
4. Revoke active sessions where possible.
5. Remove the material from the current branch and separately assess Git history,
   forks, caches and uploaded artifacts. Deleting one file in a new commit does not
   remove it from existing history.

Report a vulnerability privately through GitHub's security-reporting mechanism if
available. Do not post working credentials, OTPs or identity data in a public issue.
