# WildFluxer

Fluxer to Nexus chat integration bot for Bezgelor's WildStar server software.

WildFluxer is a relay character that:

- watches the Bezgelor Nexus chat channel over the real WildStar protocol;
- posts Nexus lines to a Fluxer channel;
- posts Fluxer lines into the Nexus chat channel;
- optionally relays its in-game guild's chat to a second Fluxer channel.

WildFluxer includes its own copy of the MIT-licensed Bezgelor Bot Kit client,
with custom chat support. It runs as a standalone client over the normal
WildStar protocol and requires no Bezgelor source checkout or server changes.
A Fluxer bot token and a dedicated Nexus account are required.

The bundled client in `wildfluxer/_botkit` comes from Bezgelor commit
`a1e28927f7a3e8dd1900291e2a338e129a97cd7e` (upstream base `168e61630` plus
local Nexus chat support). Its original MIT license is included in that directory.

## Development

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e ".[dev]"
cp -n .env.example .env
pytest
```

## Configuration

Copy `.env.example` and set the Nexus and Fluxer credentials. Nexus credentials
belong to a dedicated relay character account, not a player's account.
Set `BEZGELOR_CHARACTER` to choose the relay character by name; leave it empty
to use the account's first character.

## Guild chat

Set `FLUXER_GUILD_CHANNEL_ID` to relay guild chat to a second Fluxer channel;
leave it empty to turn guild relaying off. The relay character must be a member
of the guild, in a rank with the guild chat permission. WildFluxer learns the guild from the
roster the server sends at login (or when the character joins a guild), so no
guild id needs to be configured.

## Guild invites

Set `BEZGELOR_INVITE_GUILD` to the relay character's guild name to invite players
to it. Every two minutes the relay lists online players with /who and sends a
normal in-game guild invite to each player who is in no guild. Players accept or
decline it in game, and a player who received an invite is not invited again.
Players already in a guild are checked again after a day. The relay
character's rank needs invite permission. Leave the setting empty to turn
invites off. The ignored `guild_invites.sqlite3` stores who was invited.

## Account onboarding

Set `BEZGELOR_CONTAINER` to the name of the running Bezgelor Docker container,
`BEZGELOR_PUBLIC_HOST` to the game address players use, and `BEZGELOR_STATUS_API`
to the existing status API URL. Account onboarding uses the running Bezgelor
release's account functions through Docker RPC. The bot's service account needs
Docker access.

- `!register` opens a DM, where the user can confirm creation of a game account.
- `!password` opens a DM to confirm password recovery for that user's linked account.
- `!preorder` adds the pre-order rewards to the user's linked account, once per account:
  the rocket house deed, the Bag of Awesomeness, the gold-plated Gambler's Ruin decor
  and the Chosen of the Progenitors title. They arrive in the in-game account inventory.
  Deluxe Edition items are not included.
- `!stuck` moves a character on the user's linked account to its capital's transmat
  terminal: Illium for Dominion, Thayd for Exiles. It picks the character in game, or the
  last one played when none is; `!stuck <character name>` picks another. It is refused while
  dead, in combat or in a battleground. Each user can move a character once an hour;
  refused requests don't count. A move also starts the 5-minute cooldown of the game's
  own `/c stuck`, and `!stuck` waits for that cooldown too.
- `!status`, `!online`, `!play`, and `!help` provide server and connection information.

Set `FLUXER_COMMAND_CHANNEL_ID` to restrict commands to one channel. Leave it
empty to allow commands throughout the relay's community. Registration and
password confirmations continue privately in DMs, and `!preorder` and `!stuck` answer there.

Accounts use generated login aliases with an invalid email domain and random
passwords sent in private DMs. Recovery is tied to the user's Fluxer identity.
The ignored `onboarding.sqlite3` stores account associations and rate limits;
back it up with the deployment's data. It contains no game passwords.
