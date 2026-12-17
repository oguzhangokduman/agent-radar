"""Runs in the installed Hermes environment, only on an explicit review or decision."""
import asyncio
import hashlib
import json
import sys


async def review(client, sid, choice=None, token=None):
    # Do not revive an idle session or select a continuation by title.
    live = await client.rpc("session.list", scope="live", _timeout=4)
    if not any(sid in (s.get("session_id"), s.get("id")) for s in live["sessions"]):
        return False
    snap = await client.rpc("session.resume", session_id=sid, omit_messages=True, _timeout=5)
    if sid not in (snap.get("stored_session_id"), snap.get("session_id")):
        return False
    for item in snap.get("prompts", []):
        if (item.get("kind") != "approval" or not item.get("prompt_id")
                or item.get("execution_generation") != snap["execution_generation"]
                or not {"once", "deny"}.issubset(item.get("choices", []))
                or not (item.get("command") or item.get("edit"))):
            continue
        params = dict(session_id=snap["session_id"], prompt_id=item["prompt_id"],
                      execution_generation=snap["execution_generation"])
        raw = json.dumps([params, item], sort_keys=True)
        if len(raw) > 32000:
            continue
        key = hashlib.sha256(raw.encode()).hexdigest()
        if choice is None:
            return {"token": key, "always": "always" in item["choices"],
                    "text": json.dumps({k: item[k] for k in ("description", "command", "edit")
                                        if item.get(k)}, ensure_ascii=False, indent=2)}
        if token == key and (choice in ("once", "deny") or (choice == "always" and "always" in item["choices"])):
            result = await client.rpc("approval.respond", choice=choice, _timeout=5, **params)
            return result.get("status") == "resolved" and result.get("prompt_id") == item["prompt_id"]
    return False


async def main():
    from hermes_cli.sessions_owner import live_owner
    from hermes_cli.gateway_client import connect_gateway
    endpoint = live_owner()
    if not endpoint:
        return False
    async with connect_gateway(endpoint) as client:
        return await review(client, *sys.argv[1:])


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main())))
