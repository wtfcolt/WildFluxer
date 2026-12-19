# WildFluxer

Fluxer to Nexus chat integration bot for Bezgelor's WildStar server software.

WildFluxer is a relay character that:

- watches the Bezgelor Nexus chat channel over the real WildStar protocol;
- posts Nexus lines to a Fluxer channel;
- posts Fluxer lines into the Nexus chat channel.

The relay uses `bezgelor_botkit`, so it does not access Bezgelor's database or
world internals. A Fluxer bot token and a dedicated Nexus account are required.

## Development

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -e ../bezgelor/tools/botkit
python3 -m pip install -e ".[dev]"
cp .env.example .env
pytest
```

## Configuration

Copy `.env.example` and set the Nexus and Fluxer credentials. Nexus credentials
belong to a dedicated relay character account, not a player's account.
