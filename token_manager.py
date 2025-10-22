import os
import json
import requests
from base64 import b64encode
from datetime import datetime, timedelta, timezone
import asyncio
from dotenv import load_dotenv
import aiohttp

load_dotenv()


AUTH_URL = os.getenv("AUTH_URL")
if not AUTH_URL:
    print("⚠️ AUTH_URL not found! Check your .env file location or spelling.")

GITHUB_API = "https://api.github.com"
BRANCH = "main"

LOCAL_CONFIG_DIR = "tokens"

REPO_TOKENS = os.getenv("REPO_TOKENS")

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
WEEBOOK_URL = os.getenv("WEEBOOK_URL")

STALE_TOKEN_HOURS = 6      
MAX_TOKENS = 110           

HEADERS = {
	"Authorization": f"token {GITHUB_TOKEN}",
	"Accept": "application/vnd.github.v3+json"
}
last_commit_times = {}

def get_available_zones():
	"""Detect zones by scanning guest_accounts_{zone}.json files in CWD."""
	zones = []
	try:
		for name in os.listdir('.'):
			if name.startswith('guest_accounts_') and name.endswith('.json'):
				zone = name[len('guest_accounts_'):-len('.json')]
				if zone:
					zones.append(zone)
	except Exception as e:
		print(f"[Detect] Error scanning zones: {e}")
	# ensure last_commit_times has keys
	for z in zones:
		if z not in last_commit_times:
			last_commit_times[z] = None
	return sorted(set(zones))


def notify_discord(message: str):
	print(f"[Webhook] {message}")
	if not WEEBOOK_URL:
		print("[Webhook] Skipped sending to Discord (WEEBOOK_URL not set).")
		return
	try:
		requests.post(WEEBOOK_URL, json={"content": message}, timeout=5)
	except Exception as e:
		print(f"[Webhook] Error sending to Discord: {e}")


async def get_github_file_content(session, repo: str, path: str):
    url = f"{GITHUB_API}/repos/{repo}/contents/{path}"
    async with session.get(url, headers=HEADERS) as response:
        if response.status == 200:
            file_info = await response.json()
            download_url = file_info.get('download_url')
            if download_url:
                async with session.get(download_url, timeout=10) as content_response:
                    if content_response.status == 200:
                        content = await content_response.text()
                        return content, file_info['sha']
            return None, file_info.get('sha')
        else:
            print(f"[GitHub] get_file_content: HTTP {response.status} for {repo}/{path}")
    return None, None


async def get_github_file_commit_info(session, repo: str, path: str):
    url = f"{GITHUB_API}/repos/{repo}/commits?path={path}&page=1&per_page=1"
    async with session.get(url, headers=HEADERS) as response:
        if response.status == 200:
            commits = await response.json()
            if commits:
                date_str = commits[0]['commit']['committer']['date']
                return datetime.fromisoformat(date_str.replace('Z', '+00:00'))
    return None


async def update_github_file(session, repo: str, path: str, content: str, sha: str | None):
    url = f"{GITHUB_API}/repos/{repo}/contents/{path}"
    data = {
        "message": f"Auto update {path} @ {datetime.now(timezone.utc).isoformat()}",
        "content": b64encode(content.encode()).decode(),
        "sha": sha,
        "branch": BRANCH
    }
    try:
        async with session.put(url, headers=HEADERS, data=json.dumps(data)) as r:
            ok = r.status in [200, 201]
            if not ok:
                try:
                    body = await r.text()
                except Exception:
                    body = "<no body>"
                print(f"[GitHub] update_file: HTTP {r.status} for {repo}/{path} -> {body}")
            else:
                print(f"[GitHub] update_file: OK for {repo}/{path}")
            return ok
    except Exception as e:
        print(f"Update error for {path}: {e}")
        return False


async def get_auth_token(session, uid: str, password: str):
    if not AUTH_URL:
        print("[Auth] AUTH_URL not configured")
        return None
    try:
        async with session.get(AUTH_URL, params={"uid": uid, "password": password}, timeout=30) as res:
            if res.status == 200:
                data = await res.json()
                token = (data or {}).get("token")
                if token:
                    return token
                else:
                    print(f"[Auth] No token field in response for uid={uid}")
            else:
                print(f"[Auth] HTTP {res.status} for uid={uid}")
            return None
    except Exception as e:
        print(f"[Auth] Error for uid={uid}: {e}")
        return None


async def refresh_zone(session, zone: str):
    zone = zone.lower()

    try:
        accounts_path = f"guest_accounts_{zone}.json"
        token_path = f"tokens/token_{zone}.json"

        notify_discord(f"⏳ Refreshing `{zone}` tokens… (accounts: {accounts_path}, target: {token_path})")
        print(f"[Refresh] zone={zone} accounts_path={accounts_path} token_path={token_path}")

        if not os.path.exists(accounts_path):
            notify_discord(f"⚠️ Skipping `{zone}`: missing {accounts_path}")
            print(f"[Refresh] SKIP zone={zone} (missing accounts file)")
            return

        with open(accounts_path, "r", encoding="utf-8") as f:
            config_data = json.load(f)

        accounts = config_data[:MAX_TOKENS]

        tokens = []
        count_success = 0
        count_fail = 0
        processed_count = 0

        for acc in accounts:
            if 'uid' in acc and 'password' in acc:
                processed_count += 1
                token = await get_auth_token(session, acc['uid'], acc['password'])
                if token:
                    tokens.append({"token": token})
                    count_success += 1
                else:
                    count_fail += 1
            if processed_count % 10 == 0:
                notify_discord(f"🔄 `{zone}` progress: {processed_count}/{len(accounts)} processed…")

        notify_discord(f"🔄 `{zone}` summary: ✅ {count_success} | ❌ {count_fail} | ✍️ {len(tokens)} ready to write")
        print(f"[Refresh] zone={zone} success={count_success} fail={count_fail} write={len(tokens)}")

        _, sha = await get_github_file_content(session, REPO_TOKENS, token_path)
        print(f"[GitHub] current sha for {token_path}: {sha}")

        updated = await update_github_file(session, REPO_TOKENS, token_path, json.dumps(tokens, indent=2), sha)

        if updated:
            last_commit_times[zone] = datetime.now(timezone.utc)
            notify_discord(f"✅ `{token_path}` updated with {len(tokens)} tokens.")
            print(f"[Refresh] COMPLETE zone={zone} tokens_written={len(tokens)}")
        else:
            notify_discord(f"⚠️ Failed to update `{token_path}`.")
            print(f"[Refresh] FAILED zone={zone}")
    except Exception as e:
        notify_discord(f"❌ Error in zone `{zone}`: {str(e)}")
        print(f"[Refresh] EXCEPTION zone={zone} -> {e}")


async def check_and_refresh_on_startup(session):
    zones = get_available_zones()
    notify_discord(f"🔍 Detected zones: {', '.join(zones) if zones else '(none)'}")
    print("[Startup] Forcing initial refresh for detected zones…")
    for zone in zones:
        token_path = f"tokens/token_{zone}.json"
        exists = await github_file_exists(session, token_path)
        print(f"[Startup] {token_path} exists={exists} — proceeding to refresh")
        notify_discord(f"⏳ Initial refresh started for `{zone}`…")
        await refresh_zone(session, zone)


async def check_token_validity(session):
    while True:
        zones = get_available_zones()
        for zone in zones:
            token_path = f"tokens/token_{zone}.json"
            commit_dt = await get_github_file_commit_info(session, REPO_TOKENS, token_path)

            if commit_dt:
                time_diff = datetime.now(timezone.utc) - commit_dt

                is_stale = time_diff > timedelta(hours=STALE_TOKEN_HOURS)
                if is_stale:
                    notify_discord("`                                     `")
                    notify_discord(f"⚠️ Tokens `{zone}` expired ({time_diff}). Refreshing…")
                    print(f"[Validity] STALE zone={zone} age={time_diff}")
                    await refresh_zone(session, zone)
                else:
                    print(f"[Validity] OK zone={zone} age={time_diff}")
                    
        await asyncio.sleep(300)  

async def github_file_exists(session, filename: str) -> bool:
    url = f"https://api.github.com/repos/{REPO_TOKENS}/contents/{filename}"
    async with session.get(url, headers=HEADERS) as response:
        ok = response.status == 200
        if not ok:
            print(f"[GitHub] exists: {filename} -> HTTP {response.status}")
        return ok
