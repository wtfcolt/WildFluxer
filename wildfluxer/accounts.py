"""Create, recover and help game accounts through the running Bezgelor release."""

from __future__ import annotations

import asyncio
import json


# Keep user data out of the RPC expression and command arguments. The running
# release receives the request through stdin and returns only an outcome.
ACCOUNT_RPC = r'''
alias BezgelorDb.Accounts
alias BezgelorPortal.RateLimiter
request = IO.gets("") |> Jason.decode!()
email = request["email"]
password = request["password"]
valid_alias = is_binary(email) and Regex.match?(~r/\Awildfluxer-[0-9a-f]{24}@wildfluxer\.invalid\z/, email)
result = case {request["action"], valid_alias} do
  {"create", true} ->
    with false <- BezgelorCore.Realm.disposable?(),
         :ok <- RateLimiter.check_registration_global(),
         {:ok, _} <- Accounts.create_account(email, password) do
      "created"
    else
      {:error, :rate_limited} -> "limited"
      {:error, %Ecto.Changeset{}} ->
        if Accounts.get_by_email(email), do: "exists", else: "failed"
      _ -> "failed"
    end
  {"reset", true} ->
    with %{} = account <- Accounts.get_by_email(email),
         :ok <- Accounts.password_reset_eligibility(account),
         {:ok, _} <- Accounts.reset_password(account, password) do
      "reset"
    else
      nil -> "missing"
      _ -> "failed"
    end
  {"probe", _} -> "ready"
  _ -> "failed"
end
IO.puts("WILDFLUXER_RESULT=" <> result)
'''

# AccountItem.tbl rows of the four pre-order rewards, as the game's own "by
# pre-ordering WildStar" achievements (4724, 4725, 4726, 4752) list them.
PREORDER_ITEMS = {
    8: 'Deed to Exclusive "Piglet" House (the rocket house)',
    9: "Bag of Awesomeness",
    10: '"Gambler\'s Ruin" Model (Gold-Plated)',
    11: "Chosen of the Progenitors title",
}

# All four items or none: a failed grant rolls the others back.
PREORDER_RPC = r'''
alias BezgelorDb.{AccountItems, Accounts, Repo}
alias BezgelorWorld.Account.{Delivery, Items}
request = IO.gets("") |> Jason.decode!()
ids = request["items"]
result =
  case Accounts.get_by_email(request["email"]) do
    nil ->
      "missing"
    account ->
      held = Enum.map(AccountItems.list(account.id), & &1.account_item_id)
      if Enum.any?(ids, &(&1 in held)) do
        "already"
      else
        granted =
          Repo.transaction(fn ->
            Enum.flat_map(ids, fn id ->
              case Items.grant(account.id, id) do
                {:ok, packets} -> packets
                {:error, reason} -> Repo.rollback(reason)
              end
            end)
          end)
        case granted do
          {:ok, packets} ->
            Delivery.push_to_account(account.id, packets)
            "granted"
          _ ->
            "failed"
        end
      end
  end
IO.puts("WILDFLUXER_RESULT=" <> result)
'''

# Moves the named character, else the one in game, else the last one played, to
# its faction's capital terminal. It keeps the rules and cooldown of the game's
# own /c stuck, so it can't be used to escape a fight. Moves print
# "<moved|saved>|<city>|<character>"; refusals print a reason.
STUCK_RPC = r'''
alias BezgelorDb.{Accounts, Characters}
alias BezgelorWorld.{BindPoint, Services, Stuck, WorldManager}
alias BezgelorWorld.Housing.Exit
request = IO.gets("") |> Jason.decode!()
wanted = String.downcase(request["character"])
account = Accounts.get_by_email(request["email"])
characters = if account, do: Characters.list_characters(account.id), else: []
session = account && WorldManager.get_session(account.id)
character =
  cond do
    wanted != "" -> Enum.find(characters, &(String.downcase(&1.name) == wanted))
    session -> Enum.find(characters, &(&1.id == session.character_id))
    true -> Enum.find(characters, & &1.last_online) || List.first(characters)
  end
terminal = character && BindPoint.get(Exit.capital(character.faction_id))
left = if character, do: Stuck.Cooldowns.left_ms(character.id), else: 0
result =
  cond do
    account == nil -> "missing"
    character == nil -> "no_character"
    terminal == nil -> "failed"
    left > 0 -> "cooldown"
    true ->
      city = if character.faction_id == 166, do: "Illium", else: "Thayd"
      place = BindPoint.arrival(terminal)
      if session && session.character_id == character.id do
        zone = {session.zone_id, session.instance_id || 1}
        with true <- is_integer(session.zone_id) and is_integer(session.entity_guid),
             {:ok, now} <- BezgelorWorld.Zone.Instance.command_snapshot(zone, session.entity_guid),
             :ok <- Stuck.check_start(%{dead?: now.dead?, waiting?: false, in_combat?: now.in_combat?,
                                        world_id: now.world_id, any_combat?: false, cooldown_left_ms: 0}),
             :ok <- Services.run(character.id, fn state ->
               case BezgelorProtocol.Teleport.teleport_to(state, Map.put(place, :source, :stuck)) do
                 {:ok, packets, state} -> {:ok, packets, state}
                 {:error, reason, packets, state} -> {{:error, reason}, packets, state}
               end
             end) do
          Stuck.Cooldowns.start(character.id)
          "moved|#{city}|#{character.name}"
        else
          false -> "not_in_world"
          {:error, reason} when is_atom(reason) -> Atom.to_string(reason)
          _ -> "failed"
        end
      else
        {x, y, z} = place.position
        {rx, ry, rz} = place.rotation
        attrs = %{world_id: place.world_id, world_zone_id: place.zone_id,
                  location_x: x, location_y: y, location_z: z,
                  rotation_x: rx, rotation_y: ry, rotation_z: rz}
        case Characters.admin_teleport(character, attrs) do
          {:ok, _} ->
            Stuck.Cooldowns.start(character.id)
            "saved|#{city}|#{character.name}"
          _ ->
            "failed"
        end
      end
  end
IO.puts("WILDFLUXER_RESULT=" <> result)
'''


class AccountBackend:
    def __init__(self, container: str) -> None:
        self.container = container

    async def request(self, action: str, email: str = "", password: str = "") -> str:
        return await self._rpc(ACCOUNT_RPC, {"action": action, "email": email, "password": password})

    async def grant_preorder(self, email: str) -> str:
        return await self._rpc(PREORDER_RPC, {"email": email, "items": list(PREORDER_ITEMS)})

    async def unstick(self, email: str, character: str = "") -> str:
        return await self._rpc(STUCK_RPC, {"email": email, "character": character})

    async def _rpc(self, script: str, request: dict[str, object]) -> str:
        payload = json.dumps(request).encode() + b"\n"
        process = await asyncio.create_subprocess_exec(
            "docker", "exec", "-i", self.container, "/app/bin/bezgelor", "rpc", script,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(payload), timeout=45)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
        if process.returncode == 0:
            for line in output.decode(errors="replace").splitlines():
                if line.startswith("WILDFLUXER_RESULT="):
                    return line.partition("=")[2]
        return "failed"
