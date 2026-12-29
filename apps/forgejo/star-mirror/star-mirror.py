"""Create a Forgejo pull mirror for every public repo GITHUB_USER starred on GitHub.

Each GitHub owner gets a private Forgejo organization of the same name, so
mirrors keep their owner/repo path. Repos that already exist are left alone, and
nothing is ever deleted: a mirror outlives its star, and the repo upstream.
Forgejo itself keeps the mirrors in sync; this only adds the missing ones.
"""
# No dollar-brace expressions in this file: Flux would substitute them.
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

GITHUB_USER = os.environ["GITHUB_USER"]
GITHUB_API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
FORGEJO_API = os.environ["FORGEJO_URL"].rstrip("/") + "/api/v1"
FORGEJO_TOKEN = os.environ["FORGEJO_TOKEN"].strip()
MIRROR_INTERVAL = os.environ.get("MIRROR_INTERVAL", "8h")

# Forgejo answers a migration only once the clone is done; its own limit
# (git.timeout MIGRATE) is 7200 s.
MIGRATE_TIMEOUT = 7500


def request(method, url, headers, body=None, timeout=60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.load(res)
    except urllib.error.HTTPError as err:
        err.msg = method + " " + url + ": " + err.read().decode(errors="replace")[:500]
        raise


def forgejo(method, path, body=None, timeout=60):
    headers = {"Authorization": "token " + FORGEJO_TOKEN, "Accept": "application/json"}
    return request(method, FORGEJO_API + path, headers, body, timeout)


def find(path):
    """GET a Forgejo resource, or None if it doesn't exist."""
    try:
        return forgejo("GET", path)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise


def starred():
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "star-mirror"}
    page = 1
    while True:
        query = urllib.parse.urlencode({"per_page": 100, "page": page})
        repos = request("GET", GITHUB_API + "/users/" + GITHUB_USER + "/starred?" + query, headers)
        yield from repos
        if len(repos) < 100:
            return
        page += 1


def ensure_owner(owner, me):
    if owner.lower() == me.lower() or find("/orgs/" + owner):
        return
    forgejo("POST", "/orgs", {
        "username": owner,
        "description": "Mirror de github.com/" + owner,
        "visibility": "private",
    })
    print("created organization " + owner, flush=True)


def mirror(repo, me):
    """Return True if a mirror was created, False if the repo was already there."""
    owner, name = repo["owner"]["login"], repo["name"]
    existing = find("/repos/" + owner + "/" + name)
    if existing:
        if existing["empty"] and repo["size"] > 0:
            print("WARNING " + repo["full_name"] + ": exists but is empty, probably a failed "
                  "migration; delete it in Forgejo and the next run recreates it", flush=True)
        return False
    ensure_owner(owner, me)
    print("mirroring " + repo["full_name"] + " (" + str(repo["size"] // 1024) + " MB)", flush=True)
    forgejo("POST", "/repos/migrate", {
        # Plain git, not "github": that one makes Forgejo call the GitHub API
        # (repo info, topics) for every migration, and unauthenticated it gets
        # 60 calls an hour, fewer than a first run over all the stars needs.
        "service": "git",
        "clone_addr": repo["clone_url"],
        "repo_owner": owner,
        "repo_name": name,
        "description": repo["description"] or "",
        "private": repo["private"],
        "mirror": True,
        "mirror_interval": MIRROR_INTERVAL,
        "wiki": True,
    }, MIGRATE_TIMEOUT)
    return True


def main():
    # Fails here, before touching anything, if the token is wrong.
    me = forgejo("GET", "/user")["login"]
    repos = list(starred())
    created, failed = 0, 0
    # Smallest first, so one huge repo doesn't hold up the rest.
    for repo in sorted(repos, key=lambda r: r["size"]):
        try:
            created += mirror(repo, me)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            failed += 1
            print("ERROR " + repo["full_name"] + ": " + str(err), file=sys.stderr, flush=True)
    print(str(len(repos)) + " starred, " + str(created) + " mirrored, " + str(failed) + " failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
