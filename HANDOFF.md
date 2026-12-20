# WildFluxer and Nexus Chat Relay Handoff

## State

- WildFluxer now bundles its own MIT-licensed copy of the Bot Kit client in
  `wildfluxer/_botkit`, including Nexus chat support.
- WildFluxer runs without a separate Bezgelor checkout or server source changes.
- The earlier local Bezgelor Bot Kit commit `a1e28927f` was removed from the
  Bezgelor branch after bundling the client.
- The supplied bot and Nexus credentials are stored in the ignored `.env`.
- `.env` is ignored and must not be committed.

## Implemented

### Bundled Bot Kit client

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
- Optional guild chat relay (game channel 15) to `FLUXER_GUILD_CHANNEL_ID`. The
  bundled client decodes `ServerGuildInit` and `ServerGuildJoin` into
  `World.guilds` and `ev.GuildJoined`. The guild id is the chat id, since
  Bezgelor sends no `ServerChatJoin` for guild channels.
- Optional guild invites (`BEZGELOR_INVITE_GUILD`, `wildfluxer/recruiter.py`):
  /who sweeps in level bands every two minutes, then in-game invites by name.
  Results are kept in the ignored `guild_invites.sqlite3`. Bezgelor guilds and
  circles accept members of both factions.
- Unit tests for both relay directions.

## Verification

- WildFluxer relay and onboarding tests: 8 passed locally and on the deployment server.
- Bezgelor Bot Kit tests: 32 passed, 1 live-server test skipped because
  `BOTKIT_E2E_EMAIL` is not set.
- Confirmed the configured Fluxer bot API routes and gateway WebSocket handshake.
- On the deployment server, Nexus login and realm entry succeeded as `WildFluxer` (Exile
  human warrior, veteran start), and Nexus channel 33 was joined.
- The Fluxer bot and channel API returned HTTP 200, and the gateway sent READY.
- Account creation and password recovery were verified against the live game
  login using disposable accounts, which were closed afterward.

## Deployment

WildFluxer is installed in `~/wildfluxer`, using its own virtual environment
and `.env` with mode `600`. Set the target hosts in `.env`.

The user systemd service is enabled and starts automatically. Manage it with
`systemctl --user status wildfluxer`, `systemctl --user restart wildfluxer`,
and `journalctl --user-unit wildfluxer -f` on the server.

Account onboarding is enabled through `BEZGELOR_CONTAINER`, with connection
instructions configured by `BEZGELOR_PUBLIC_HOST`. The bot opens a private DM
for `!register` and `!password`; confirmation is required before generating
credentials. Set `FLUXER_COMMAND_CHANNEL_ID` to restrict commands to one channel;
leave it empty to allow them throughout the community. Account ownership and request limits are stored in the ignored
`onboarding.sqlite3` database. Preserve that file when redeploying.

## Start the Relay

```bash
cd /path/to/wildfluxer
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e ".[dev]"
wildfluxer
```

## Remaining Work

1. Rotate the Fluxer bot token because it was shared in chat.
2. Improve gateway reconnect handling and structured logging.
3. Add message splitting, formatting, and outbound rate limiting.
4. Test real bidirectional chat end to end.
5. Decide whether Nexus messages should use the custom Nexus channel or Trade.

## Key Files

- `WildFluxer/wildfluxer/relay.py`: channel relay behavior.
- `WildFluxer/wildfluxer/fluxer.py`: Fluxer REST and gateway transport.
- `WildFluxer/wildfluxer/main.py`: Nexus login and relay startup.
- `WildFluxer/wildfluxer/config.py`: environment configuration.
- `WildFluxer/.env`: ignored runtime credentials.
- `wildfluxer/_botkit/server_messages.py`: Nexus join decoder.
- `wildfluxer/_botkit/events.py`: Nexus join event.
