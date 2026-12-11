"""TikTok Content Posting API, "upload to inbox" mode, for Snip Poster.

Videos land in the creator's TikTok inbox as drafts; they finish and post from the
TikTok app. Sign-in uses Login Kit for Desktop (localhost redirect + PKCE).
Several TikTok accounts can be linked to the one developer app; each has its own
tokens. Credentials and tokens live in tiktok.json (owner-only permissions) and are
never sent to the dashboard.
"""
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("SNIP_POSTER_TIKTOK_API", "https://open.tiktokapis.com")  # override only for testing
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = API + "/v2/oauth/token/"
INIT_URL = API + "/v2/post/publish/inbox/video/init/"
STATUS_URL = API + "/v2/post/publish/status/fetch/"
USER_URL = API + "/v2/user/info/?fields=open_id,display_name,avatar_url"
CREATOR_URL = API + "/v2/post/publish/creator_info/query/"
DIRECT_URL = API + "/v2/post/publish/video/init/"
LIST_URL = API + "/v2/video/list/?fields=id,title,create_time,duration,share_url,view_count,like_count,comment_count,share_count"
# video.list: read your posts, to confirm what got posted.
# Direct Post (video.publish, direct_post() below) is left out: until TikTok audits the app it only works
# for accounts that are set to private (tested 2026-11-10: unaudited_client_can_only_post_to_private_accounts).
SCOPES = "user.info.basic,video.upload,video.list"

TOKEN_KEYS = ("access_token", "refresh_token", "expires_at", "refresh_expires_at", "open_id", "display_name", "scope")

MAX_SINGLE_CHUNK = 64 * 1024 * 1024  # files up to this size go in one PUT
CHUNK_SIZE = 10 * 1024 * 1024        # otherwise 10 MB chunks (TikTok allows 5-64 MB)
MIME = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}

FRIENDLY = {
    "spam_risk_too_many_pending_share":
        "TikTok holds at most 5 unfinished drafts per day. Post the ones in your TikTok inbox to make room.",
    "spam_risk_user_banned_from_posting": "TikTok says this account can't post right now.",
    "access_token_invalid": "The TikTok connection expired. Reconnect it in Snip Poster.",
    "invalid_grant": "The TikTok connection expired. Reconnect it in Snip Poster.",
    "scope_not_authorized": "Snip Poster wasn't given upload permission. Reconnect and allow video uploads.",
    "rate_limit_exceeded": "TikTok is rate limiting uploads; it'll try again later.",
    "not_connected": "TikTok isn't connected yet.",
    "unaudited_client_can_only_post_to_private_accounts":
        "TikTok only lets unreviewed apps post to private accounts, so this account can't use Direct Post.",
    "spam_risk_too_many_posts": "This account reached TikTok's daily posting limit for apps.",
    "reached_active_user_cap": "Snip Poster reached TikTok's daily limit of accounts that can post.",
    "privacy_level_option_mismatch": "TikTok didn't accept the post's privacy setting.",
    "network": "Couldn't reach TikTok. Check the internet connection.",
}


class TikTokError(Exception):
    def __init__(self, code, message=""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message

    def friendly(self):
        return FRIENDLY.get(self.code) or (self.message or self.code)


class TikTok:
    def __init__(self, path, redirect_uri):
        self.path = path
        self.redirect_uri = redirect_uri
        self.lock = threading.RLock()
        self.pending_auth = {}  # state -> PKCE verifier, for the sign-in in progress
        self.data = self._load()

    # ---------- storage ----------
    # tiktok.json: {"client_key", "client_secret", "accounts": {open_id: {tokens, display_name, scope}}}

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data.setdefault("accounts", {})
        if data.get("refresh_token"):  # one-account versions kept the tokens at the top level
            acct = {k: data.pop(k) for k in TOKEN_KEYS if k in data}
            data["accounts"][acct.get("open_id") or "main"] = acct
        return data

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)

    # ---------- status ----------

    def configured(self):
        return bool(self.data.get("client_key") and self.data.get("client_secret"))

    def account_ids(self):
        """Linked accounts, in the order they were added."""
        return list(self.data["accounts"])

    def name(self, acct):
        a = self.data["accounts"].get(acct) or {}
        return a.get("display_name") or "TikTok account"

    def connected(self, acct=None):
        """Whether this account (or, with none given, any account) can be used."""
        if acct is None:
            return any(self.connected(a) for a in self.data["accounts"])
        a = self.data["accounts"].get(acct)
        return bool(self.configured() and a and a.get("refresh_token")
                    and time.time() < a.get("refresh_expires_at", 0))

    def can_list(self, acct):
        """Whether this account's connection may read its posted videos (granted at sign-in)."""
        return self.connected(acct) and "video.list" in self.data["accounts"][acct].get("scope", "")

    def public(self):
        """What the dashboard may see: never the secret or tokens."""
        return {
            "configured": self.configured(), "connected": self.connected(),
            "client_key": self.data.get("client_key", ""), "redirect_uri": self.redirect_uri,
            "accounts": [{"id": a, "name": self.name(a), "connected": self.connected(a),
                          "can_list": self.can_list(a), "can_publish": self.can_publish(a)} for a in self.data["accounts"]],
        }

    def set_credentials(self, client_key, client_secret):
        client_key = (client_key or "").strip()
        client_secret = (client_secret or "").strip()
        if not client_key:
            raise TikTokError("invalid_param", "Enter the Client key.")
        with self.lock:
            changed = client_key != self.data.get("client_key")
            self.data["client_key"] = client_key
            if client_secret:
                self.data["client_secret"] = client_secret
            elif changed or not self.data.get("client_secret"):
                raise TikTokError("invalid_param", "Enter the Client secret.")
            if changed:  # sign-ins belong to the old app
                self.data["accounts"] = {}
            self._save()

    def can_publish(self, acct):
        """Whether this account's connection allows Direct Post (granted at sign-in)."""
        return self.connected(acct) and "video.publish" in self.data["accounts"][acct].get("scope", "")

    def disconnect(self, acct):
        with self.lock:
            self.data["accounts"].pop(acct, None)
            self._save()

    # ---------- sign-in (Login Kit for Desktop) ----------

    def auth_url(self):
        if not self.configured():
            raise TikTokError("invalid_param", "Save your Client key and secret first.")
        verifier = secrets.token_urlsafe(64)  # 86 chars from the unreserved set
        state = secrets.token_urlsafe(16)
        self.pending_auth = {state: verifier}
        return AUTH_URL + "?" + urllib.parse.urlencode({
            "client_key": self.data["client_key"], "scope": SCOPES, "response_type": "code",
            "redirect_uri": self.redirect_uri, "state": state,
            "disable_auto_auth": 1,  # always show the approval page, so you see which account is signing in
            # TikTok's desktop flow wants the hex SHA-256 of the verifier (not base64url)
            "code_challenge": hashlib.sha256(verifier.encode()).hexdigest(),
            "code_challenge_method": "S256",
        })

    def finish_auth(self, state, code):
        """Store the account that just approved Snip Poster. Returns (open_id, is_new)."""
        verifier = self.pending_auth.pop(state, None)
        if not verifier:
            raise TikTokError("bad_state", "That sign-in link is stale. Press Connect again.")
        with self.lock:
            j = self._token({"grant_type": "authorization_code", "code": code,
                             "redirect_uri": self.redirect_uri, "code_verifier": verifier})
            if "video.upload" not in j.get("scope", ""):
                raise TikTokError("scope_not_authorized")
            acct = j.get("open_id") or "main"
            is_new = acct not in self.data["accounts"]
            self.data["accounts"].setdefault(acct, {})
            self._store_tokens(acct, j)
            try:
                user = self._api(acct, USER_URL, method="GET").get("user", {})
                self.data["accounts"][acct]["display_name"] = user.get("display_name", "")
            except TikTokError:
                pass  # the name is just for display
            self._save()
            return acct, is_new

    def _token(self, fields):
        body = {"client_key": self.data["client_key"], "client_secret": self.data["client_secret"], **fields}
        req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(body).encode(), headers={
            "Content-Type": "application/x-www-form-urlencoded", "Cache-Control": "no-cache"})
        j = self._call(req)
        if "access_token" not in j:
            err = j.get("error") or "token_error"
            if isinstance(err, dict):  # some endpoints nest it: {"error": {"code", "message"}}
                err, desc = err.get("code") or "token_error", err.get("message", "")
            else:
                desc = j.get("error_description", "")
            raise TikTokError(str(err), desc)
        return j

    def _store_tokens(self, acct, j):
        t = time.time()
        self.data["accounts"][acct].update(
            access_token=j["access_token"], refresh_token=j["refresh_token"],
            expires_at=t + int(j.get("expires_in", 86400)),
            refresh_expires_at=t + int(j.get("refresh_expires_in", 365 * 86400)),
            open_id=j.get("open_id", ""), scope=j.get("scope", ""))

    def _access_token(self, acct, force_refresh=False):
        with self.lock:
            if not self.connected(acct):
                raise TikTokError("not_connected")
            a = self.data["accounts"][acct]
            if force_refresh or time.time() > a.get("expires_at", 0) - 300:
                try:
                    self._store_tokens(acct, self._token({"grant_type": "refresh_token",
                                                          "refresh_token": a["refresh_token"]}))
                except TikTokError as e:
                    if e.code in ("invalid_grant", "invalid_request", "access_token_invalid"):
                        a["refresh_expires_at"] = 0  # shows as needing to reconnect
                    raise
                finally:
                    self._save()
            return a["access_token"]

    # ---------- HTTP ----------

    def _call(self, req, timeout=60):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return json.loads(raw)  # TikTok puts error details in a JSON body
            except ValueError:
                raise TikTokError(f"http_{e.code}", raw[:200].decode(errors="replace"))
        except (urllib.error.URLError, OSError) as e:
            raise TikTokError("network", str(getattr(e, "reason", e)))

    def _api(self, acct, url, body=None, method="POST", retried=False):
        req = urllib.request.Request(
            url, method=method, data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + self._access_token(acct, force_refresh=retried),
                     "Content-Type": "application/json; charset=UTF-8"})
        j = self._call(req)
        err = j.get("error") or {}
        code = err.get("code") if isinstance(err, dict) else err
        if code and code != "ok":
            if code == "access_token_invalid" and not retried:
                return self._api(acct, url, body, method, retried=True)
            raise TikTokError(code, err.get("message", "") if isinstance(err, dict) else "")
        return j.get("data") or {}

    # ---------- posting ----------

    def upload_to_inbox(self, acct, path):
        """Upload a video file to this account's TikTok inbox. Returns the publish_id."""
        return self._upload(acct, INIT_URL, path, {})

    def creator_info(self, acct):
        """What this account may post right now: privacy_level_options, max_video_post_duration_sec, ..."""
        return self._api(acct, CREATOR_URL, {})

    def direct_post(self, acct, path, caption, privacy="SELF_ONLY"):
        """Post a video with its caption straight to the profile. Returns the publish_id.
        Until TikTok audits the app, posts can only be private ("Only me")."""
        options = self.creator_info(acct).get("privacy_level_options") or []
        if privacy not in options:
            raise TikTokError("privacy_level_option_mismatch",
                              f"This account can't post as {privacy} (allowed: {', '.join(options) or 'none'}).")
        return self._upload(acct, DIRECT_URL, path, {"post_info": {
            "title": caption[:2200], "privacy_level": privacy,
            "disable_comment": False, "disable_duet": False, "disable_stitch": False,
            "brand_content_toggle": False, "brand_organic_toggle": False}})

    def _upload(self, acct, init_url, path, extra):
        size = os.path.getsize(path)
        if size <= MAX_SINGLE_CHUNK:
            chunk, count = size, 1
        else:
            chunk, count = CHUNK_SIZE, size // CHUNK_SIZE  # trailing bytes ride on the last chunk
        data = self._api(acct, init_url, {**extra, "source_info": {
            "source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}})
        publish_id, upload_url = data["publish_id"], data["upload_url"]
        mime = MIME.get(os.path.splitext(path)[1].lower(), "video/mp4")
        with open(path, "rb") as f:
            for i in range(count):
                start = i * chunk
                end = size - 1 if i == count - 1 else start + chunk - 1
                f.seek(start)
                blob = f.read(end - start + 1)
                self._put_chunk(upload_url, blob, start, end, size, mime)
        return publish_id

    def _put_chunk(self, url, blob, start, end, size, mime):
        dropped = False  # a connection lost after TikTok got the bytes: re-sending them gets 416 (already have it)
        for attempt in range(3):
            req = urllib.request.Request(url, data=blob, method="PUT", headers={
                "Content-Type": mime, "Content-Length": str(len(blob)),
                "Content-Range": f"bytes {start}-{end}/{size}"})
            try:
                urllib.request.urlopen(req, timeout=300).close()  # 206 = more to come, 201 = done
                return
            except urllib.error.HTTPError as e:
                if e.code == 416 and dropped:
                    return
                if e.code < 500 or attempt == 2:
                    raise TikTokError(f"upload_http_{e.code}", "TikTok rejected the video upload.")
            except (urllib.error.URLError, OSError) as e:
                dropped = True
                if attempt == 2:
                    raise TikTokError("network", str(getattr(e, "reason", e)))
            time.sleep(3 * (attempt + 1))

    def list_posts(self, acct, since):
        """This account's public posts created at or after `since` (unix time), newest first:
        [{"id", "title", "create_time", "duration", "share_url", "view_count", "like_count", "comment_count", "share_count"}]."""
        posts, cursor = [], None
        for _ in range(5):  # at most 100 posts back
            body = {"max_count": 20}
            if cursor:
                body["cursor"] = cursor
            data = self._api(acct, LIST_URL, body)
            batch = data.get("videos") or []
            posts += batch
            if not data.get("has_more") or not batch or min(p.get("create_time", 0) for p in batch) < since:
                break
            cursor = data.get("cursor")
        return [p for p in posts if p.get("create_time", 0) >= since]

    def status(self, acct, publish_id):
        """PROCESSING_UPLOAD / PROCESSING_DOWNLOAD / SEND_TO_USER_INBOX / PUBLISH_COMPLETE / FAILED."""
        return self._api(acct, STATUS_URL, {"publish_id": publish_id})
