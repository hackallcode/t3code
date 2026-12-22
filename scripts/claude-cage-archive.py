"""Mirror new T3 Code archives to Claude Cage while this example is running."""

import argparse
import json
import sqlite3
import subprocess
import time
from pathlib import Path
from uuid import UUID


def archives(db, instance):
    # A Claude session can be shared. One open thread must keep it available.
    return dict(db.execute("""
        SELECT json_extract(p.payload_json, '$.nativeThreadRef.nativeId') AS native_id,
               max(t.archived_at)
        FROM orchestration_v2_projection_provider_threads AS p
        LEFT JOIN orchestration_v2_projection_threads AS t USING (thread_id)
        WHERE p.driver = 'claudeAgent'
        GROUP BY native_id
        HAVING native_id IS NOT NULL AND count(*) = count(t.archived_at)
           AND min(coalesce(p.provider_instance_id = ?, 0)) = 1
    """, (instance,)))


def request(method, suffix=""):
    result = subprocess.run(
        ["cage", "agent", "request", method, "/api/cli/sessions" + suffix],
        stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=20,
    )
    response = json.loads(result.stdout)
    if response["status"] != "completed":
        raise RuntimeError("Cage request failed")
    return response["data"]["body"]


def sync(db, instance, directory, processed, apply):
    current = archives(db, instance)
    pending = {key: stamp for key, stamp in current.items() if processed.get(key) != stamp}
    if not pending:
        return current

    for session in request("GET")["sessions"]:
        sid = session["id"]
        if str(UUID(sid)) != sid:
            continue
        # Cage's session list uses a different ID from the underlying Claude CLI.
        try:
            entry = json.loads((directory / (sid + ".json")).read_bytes())
        except FileNotFoundError:
            # A session may have disappeared since the list request.
            continue
        native = entry.get("cli_id")
        if entry["id"] != sid or native not in pending:
            continue
        if session.get("active") is not False or session.get("running") is not False:
            continue
        if archives(db, instance).get(native) != pending[native]:
            continue
        if apply:
            if request("POST", "/" + sid + "/archive").get("ok") is not True:
                raise RuntimeError("Cage archive failed")
        print("Archived" if apply else "Would archive", sid, flush=True)
        processed[native] = pending[native]
    return {key: stamp for key, stamp in current.items() if processed.get(key) == stamp}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", help="Cage provider instance ID in T3 Code")
    parser.add_argument("--apply", action="store_true", help="archive instead of previewing")
    args = parser.parse_args()
    directory = Path.home() / ".claude-cage/mobile-cli-sessions"
    database = Path.home() / ".t3/userdata/statev2.sqlite"
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    # Ignore earlier archives, including sessions restored manually in Cage.
    processed = archives(db, args.instance)
    print("Watching" if args.apply else "Previewing", args.instance, flush=True)
    while True:
        time.sleep(30)
        try:
            processed = sync(db, args.instance, directory, processed, args.apply)
        except (OSError, subprocess.SubprocessError, sqlite3.OperationalError, ValueError) as error:
            print("Will retry:", type(error).__name__, flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
