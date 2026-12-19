# WildFluxer and Nexus Chat Relay Handoff

## State

- WildFluxer repository: committed and pushed to `main`.
- Bezgelor Bot Kit changes: implemented and locally committed; not pushed to
  `jrimmer/bezgelor` because the checkout does not identify a user-owned fork.
- The supplied bot and Nexus credentials are stored only in
  `/home/wtfcolt/Documents/WildFluxer/.env`.
- `.env` is ignored and must not be committed.

## Implemented

### Bezgelor Bot Kit

- Decodes `ServerChatJoin`.
- Provides `ev.ChatJoined`.
- Stores joined channels in `World.chat_channels`.
- Adds `chat_id` support to `Bot.say()`.
- Added unit coverage for joining and decoding Nexus channels.

### WildFluxer

- Nexus-to-Fluxer relay logic.
- Fluxer-to-Nexus relay logic.
- Self-hosted Fluxer API and gateway configuration.
- Environment loader for `.env`.
- Loop prevention for relay-originated and `[Fluxer]` messages.
- Unit tests for both relay directions.

## Verification

- WildFluxer relay tests: 2 passed.
- Bezgelor Bot Kit tests: 33 passed, 1 live-server test skipped because
  `BOTKIT_E2E_EMAIL` is not set.
- Confirmed the Fluxer bot API routes under `https://chat.thereckless.net/api`
  and the gateway WebSocket handshake.

## Start the Relay

```bash
cd /home/wtfcolt/Documents/WildFluxer
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e "../bezgelor/tools/botkit"
python3 -m pip install -e ".[dev]"
wildfluxer
```

## Remaining Work

1. Rotate the Fluxer bot token because it was shared in chat.
2. Confirm the dedicated Nexus account can log in and enter the realm.
3. Confirm Nexus channel 33 join packets are received.
4. Add production reconnect supervision and structured logging.
5. Add message splitting, formatting, and outbound rate limiting.
6. Test real bidirectional chat end to end.
7. Push the Bezgelor Bot Kit commit to a fork or issue a PR to `jrimmer/bezgelor`.
8. Decide whether Nexus messages should use the custom Nexus channel or Trade.

## Key Files

- `WildFluxer/wildfluxer/relay.py`: channel relay behavior.
- `WildFluxer/wildfluxer/fluxer.py`: Fluxer REST and gateway transport.
- `WildFluxer/wildfluxer/main.py`: Nexus login and relay startup.
- `WildFluxer/wildfluxer/config.py`: environment configuration.
- `WildFluxer/.env`: ignored runtime credentials.
- `bezgelor/tools/botkit/bezgelor_botkit/server_messages.py`: Nexus join decoder.
- `bezgelor/tools/botkit/bezgelor_botkit/events.py`: Nexus join event.
