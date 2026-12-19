"""Create and recover game accounts through the running Bezgelor release."""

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


class AccountBackend:
    def __init__(self, container: str) -> None:
        self.container = container

    async def request(self, action: str, email: str = "", password: str = "") -> str:
        payload = json.dumps({"action": action, "email": email, "password": password}).encode() + b"\n"
        process = await asyncio.create_subprocess_exec(
            "docker", "exec", "-i", self.container, "/app/bin/bezgelor", "rpc", ACCOUNT_RPC,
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
