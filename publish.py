#!/usr/bin/env python3
"""Publishes approved posts to Mahroum Tours' Facebook Pages and Instagram accounts.

Each post is one file in posts/. Each destination of a post is tried once only:
it is recorded in state/ and pushed BEFORE the call to Meta, so a crash can never
cause the same post to go out twice. Standard library only.

  python publish.py            publish whatever is due
  python publish.py --check    test the key and list the accounts, publish nothing
  python publish.py --validate check the post files, no network
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API = "https://graph.facebook.com/v26.0"
PAGES = {
    "nazareth": "627939110693318",  # Mahroum Tours + @mahroum_tours
    "tamra": "437450026798319",  # Mahroum Tours Tamra + @mahroumtourstamra
}
NETWORKS = ("facebook", "instagram")
TYPES = ("post", "story")
MAX_LATE = timedelta(hours=6)  # an old offer must not go out by surprise


class MetaError(Exception):
    """Meta answered with an error: nothing was published by that call."""


class Uncertain(Exception):
    """No clear answer: the post may or may not be live."""


def call(method, path, token, **params):
    url, data = f"{API}/{path}", None
    encoded = urllib.parse.urlencode(params)
    if method == "GET":
        url += f"?{encoded}" if encoded else ""
    else:
        data = encoded.encode()
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            info = json.load(error)["error"]
        except Exception:
            info = {}
        text = info.get("error_user_msg") or info.get("message") or "no details"
        message = f"{text} (HTTP {error.code}, code {info.get('code')})"
        if error.code >= 500:
            raise Uncertain(message) from None
        raise MetaError(message) from None
    except (OSError, ValueError) as error:
        raise Uncertain(f"no clear answer from Meta: {type(error).__name__}") from None


def load_post(path):
    """Returns (post, problems)."""
    try:
        post = json.loads(path.read_text("utf-8"))
    except ValueError as error:
        return None, [f"not valid JSON: {error}"]
    problems = []
    if not re.fullmatch(r"[a-z0-9-]+", path.stem):
        problems.append("file name: use a-z, 0-9 and - only")
    if not isinstance(post.get("approved"), bool):
        problems.append("approved: must be true or false")
    if post.get("type") not in TYPES:
        problems.append(f"type: one of {TYPES}")
    for key, allowed in (("pages", PAGES), ("networks", NETWORKS)):
        values = post.get(key)
        if not isinstance(values, list) or not values or set(values) - set(allowed):
            problems.append(f"{key}: a list from {list(allowed)}")
        elif len(set(values)) != len(values):
            problems.append(f"{key}: has a repeated value")
    try:
        if datetime.fromisoformat(post["publish_at"]).tzinfo is None:
            problems.append("publish_at: needs a UTC offset, like +02:00")
    except (KeyError, TypeError, ValueError):
        problems.append("publish_at: like 2027-01-05T18:00:00+02:00")
    images = post.get("images")
    limit = 1 if post.get("type") == "story" else 10
    if not isinstance(images, list) or not 1 <= len(images) <= limit:
        problems.append(f"images: a list of 1 to {limit}")
    else:
        for name in images:
            file = (ROOT / "media" / str(name)).resolve()
            if (ROOT / "media").resolve() not in file.parents or not file.is_file():
                problems.append(f"image not in media/: {name}")
            elif file.read_bytes()[:3] != b"\xff\xd8\xff":
                problems.append(f"image is not a JPEG: {name}")
            elif file.stat().st_size > 8_000_000:
                problems.append(f"image is over 8 MB: {name}")
    caption = post.get("caption", "")
    if not isinstance(caption, str) or len(caption) > 2200:
        problems.append("caption: text of up to 2200 characters")
    elif post.get("type") == "post" and not caption.strip():
        problems.append("caption: missing")
    elif re.search(r"\d-\d", caption):
        problems.append("caption: write phone numbers without '-', it flips them in Arabic text")
    return post, problems


def image_url(name):
    repo, sha = os.environ["GITHUB_REPOSITORY"], os.environ["MEDIA_SHA"]
    return f"https://raw.githubusercontent.com/{repo}/{sha}/media/{urllib.parse.quote(name)}"


def publish_facebook(page, post):
    urls, page_id, token = [image_url(n) for n in post["images"]], page["id"], page["token"]
    if post["type"] == "post" and len(urls) == 1:
        done = call("POST", f"{page_id}/photos", token, url=urls[0], message=post["caption"])
        return done.get("post_id") or done["id"]
    photos = [call("POST", f"{page_id}/photos", token, url=u, published="false")["id"] for u in urls]
    if post["type"] == "story":
        done = call("POST", f"{page_id}/photo_stories", token, photo_id=photos[0])
        return done.get("post_id") or "ok"
    attached = json.dumps([{"media_fbid": photo} for photo in photos])
    return call("POST", f"{page_id}/feed", token, message=post["caption"], attached_media=attached)["id"]


def wait_ready(container, token):
    for _ in range(30):
        status = call("GET", container, token, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise MetaError(f"Instagram could not process the image ({status})")
        time.sleep(4)
    raise MetaError("Instagram took too long to process the image")


def publish_instagram(page, post):
    account, token = page["instagram"], page["token"]
    if not account:
        raise MetaError("no Instagram account is linked to this Page")
    urls = [image_url(n) for n in post["images"]]
    if post["type"] == "story":
        params = {"media_type": "STORIES", "image_url": urls[0]}
    elif len(urls) == 1:
        params = {"image_url": urls[0], "caption": post["caption"]}
    else:
        children = []
        for url in urls:
            child = call("POST", f"{account}/media", token, image_url=url, is_carousel_item="true")["id"]
            wait_ready(child, token)
            children.append(child)
        params = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": post["caption"]}
    container = call("POST", f"{account}/media", token, **params)["id"]
    wait_ready(container, token)
    return call("POST", f"{account}/media_publish", token, creation_id=container)["id"]


PUBLISHERS = {"facebook": publish_facebook, "instagram": publish_instagram}


def get_page(name, token):
    info = call("GET", PAGES[name], token, fields="name,access_token,instagram_business_account{id,username}")
    if not info.get("access_token"):
        raise MetaError("the key has no publishing access to this Page")
    instagram = info.get("instagram_business_account") or {}
    return {
        "id": PAGES[name],
        "name": info.get("name"),
        "token": info["access_token"],
        "instagram": instagram.get("id"),
        "username": instagram.get("username"),
    }


def push_state(message):
    """Saves state/ to GitHub. Raises if it could not, so nothing is published unrecorded."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True)

    git("add", "state")
    git("commit", "-m", message)
    for attempt in range(4):
        try:
            git("push", "origin", "HEAD:main")
            return
        except subprocess.CalledProcessError:
            if attempt == 3:
                raise
            time.sleep(2)
            git("pull", "--rebase", "origin", "main")


def now():
    return datetime.now(timezone.utc)


def run(token):
    failed = False
    pages = {}
    for path in sorted((ROOT / "posts").glob("*.json")):
        post, problems = load_post(path)
        if problems:
            print(f"[{path.stem}] SKIPPED: " + "; ".join(problems))
            failed = True
            continue
        due = datetime.fromisoformat(post["publish_at"])
        if not post["approved"] or now() < due:
            continue
        state_file = ROOT / "state" / path.name
        state = json.loads(state_file.read_text("utf-8")) if state_file.exists() else {}
        targets = [f"{p}/{n}" for p in post["pages"] for n in post["networks"]]
        todo = [t for t in targets if t not in state]
        if not todo:
            continue

        def save(message):
            state_file.parent.mkdir(exist_ok=True)
            state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", "utf-8")
            push_state(message)

        if now() - due > MAX_LATE:
            for target in todo:
                state[target] = {"status": "missed", "at": now().isoformat(timespec="seconds")}
            save(f"{path.stem}: missed")
            print(f"[{path.stem}] MISSED: more than {MAX_LATE} late, not published")
            failed = True
            continue

        # Claim first. A target left at "started" is never retried by itself.
        for target in todo:
            state[target] = {"status": "started", "at": now().isoformat(timespec="seconds")}
        save(f"{path.stem}: started")
        for target in todo:
            page_name, network = target.split("/")
            try:
                if page_name not in pages:
                    pages[page_name] = get_page(page_name, token)
                result = {"status": "published", "id": PUBLISHERS[network](pages[page_name], post)}
            except MetaError as error:
                result = {"status": "failed", "error": str(error)}
            except Exception as error:
                detail = str(error) if isinstance(error, Uncertain) else type(error).__name__
                result = {"status": "check_by_hand", "error": detail}
            state[target] = {**result, "at": now().isoformat(timespec="seconds")}
            failed |= result["status"] != "published"
            print(f"[{path.stem}] {target}: {json.dumps(result, ensure_ascii=False)}")
        save(f"{path.stem}: done")
    return 1 if failed else 0


def check(token):
    failed = False
    for name in PAGES:
        try:
            page = get_page(name, token)
            print(f"OK  {name}: {page['name']} | Instagram: @{page['username'] or 'NOT LINKED'}")
            failed |= not page["instagram"]
        except (MetaError, Uncertain) as error:
            print(f"ERROR  {name}: {error}")
            failed = True
    return 1 if failed else 0


def validate():
    failed = False
    for path in sorted((ROOT / "posts").glob("*.json")):
        _, problems = load_post(path)
        print(f"{path.stem}: " + ("; ".join(problems) or "OK"))
        failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    if "--validate" in sys.argv:
        sys.exit(validate())
    key = os.environ.get("META_TOKEN", "").strip()
    if not key:
        sys.exit("META_TOKEN is missing: add it under Settings > Secrets and variables > Actions")
    sys.exit(check(key) if "--check" in sys.argv else run(key))
