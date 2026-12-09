"""
Threads API 게시 로직
- 로컬 PNG → 공개 URL (imgur 또는 catbox) 업로드
- 이미지 7장을 캐러셀 1개로 게시 + 본문 텍스트
- 본문 게시 후 댓글 → 대댓글 → 대대댓글 ... 순서로 체인 게시
"""
import base64
import json
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
# Windows 콘솔(cp949)에서 이모지 출력 시 오류 방지
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass
load_dotenv(BASE_DIR / ".env", override=True)  # 시스템 환경변수보다 .env 우선

GRAPH = "https://graph.threads.net/v1.0"
URL_CACHE_FILE = BASE_DIR / "uploaded_urls.json"


def log(msg):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line, flush=True)
    with open(BASE_DIR / "publisher.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


class ThreadsError(Exception):
    pass


def env_value(name, required_msg=None):
    """.env 값 읽기. 예시 문구(한글)가 그대로 남아 있으면 알기 쉬운 오류를 냄.
    (토큰은 HTTP 헤더로 전송되는데 한글이 섞이면 'latin-1' 인코딩 오류가 남)"""
    v = os.getenv(name, "").strip().strip('"').strip("'")
    if not v:
        if required_msg:
            raise ThreadsError(required_msg)
        return ""
    if not v.isascii():
        raise ThreadsError(f".env 의 {name} 값이 아직 예시 문구 그대로예요 ('{v[:15]}...'). 실제 값으로 바꿔 주세요.")
    return v


# ─────────────────────────────────────────────
# 1) 이미지 호스팅
# ─────────────────────────────────────────────
def _load_url_cache():
    if URL_CACHE_FILE.exists():
        return json.loads(URL_CACHE_FILE.read_text(encoding="utf-8"))
    return {}


def _save_url_cache(cache):
    URL_CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def upload_to_imgur(path: Path) -> str:
    client_id = env_value("IMGUR_CLIENT_ID", "IMGUR_CLIENT_ID 가 .env 에 없습니다. (또는 IMAGE_HOST=catbox 사용)")
    with open(path, "rb") as f:
        r = requests.post(
            "https://api.imgur.com/3/image",
            headers={"Authorization": f"Client-ID {client_id}"},
            files={"image": f},
            data={"type": "file"},
            timeout=60,
        )
    data = r.json() if r.content else {}
    if r.status_code != 200 or not data.get("success"):
        raise ThreadsError(f"imgur 업로드 실패 ({path.name}): {r.status_code} {r.text[:300]}")
    return data["data"]["link"]


def upload_to_catbox(path: Path) -> str:
    # 무료·무가입 파일 호스팅 (키 필요 없음)
    with open(path, "rb") as f:
        r = requests.post(
            "https://catbox.moe/user/api.php",
            data={"reqtype": "fileupload"},
            files={"fileToUpload": f},
            timeout=120,
        )
    url = r.text.strip()
    if r.status_code != 200 or not url.startswith("https://"):
        raise ThreadsError(f"catbox 업로드 실패 ({path.name}): {r.status_code} {r.text[:300]}")
    return url


def _github_settings():
    token = env_value("GITHUB_TOKEN", "GITHUB_TOKEN 이 .env 에 없습니다.")
    repo = env_value("GITHUB_REPO", "GITHUB_REPO(예: 아이디/cardnews) 가 .env 에 없습니다.")
    # https://github.com/아이디/레포.git 처럼 넣어도 아이디/레포 로 정리
    for prefix in ("https://", "http://", "github.com/", "www.github.com/"):
        if repo.lower().startswith(prefix):
            repo = repo[len(prefix):]
    repo = repo.strip("/").removesuffix(".git")
    if repo.count("/") != 1:
        raise ThreadsError(f"GITHUB_REPO 는 '깃허브아이디/레포이름' 형식이어야 합니다. 지금 값: {repo}")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return token, repo, headers


def github_diagnose(verbose=True):
    """토큰·레포·권한을 단계별로 점검하고 원인을 한국어로 알려줌. 문제 없으면 repo 정보 반환."""
    token, repo, headers = _github_settings()
    say = print if verbose else (lambda *a: None)
    masked = f"{token[:11]}...{token[-4:]} (길이 {len(token)})"
    say(f"[1] 토큰: {masked}")
    say(f"    레포: {repo}")
    say(f"    요청 URL: https://api.github.com/repos/{repo}")

    me = requests.get("https://api.github.com/user", headers=headers, timeout=30)
    say(f"[2] 토큰 로그인 확인: HTTP {me.status_code}")
    if me.status_code == 401:
        raise ThreadsError("GitHub 토큰이 잘못됐거나 만료됐어요. 토큰을 다시 복사해 .env 에 붙여넣어 주세요 (앞뒤 공백·따옴표 없이).")
    if me.status_code == 200:
        say(f"    토큰 주인: {me.json().get('login')}")

    anon = requests.get(f"https://api.github.com/repos/{repo}", timeout=30)
    say(f"[3] 레포 공개 여부(토큰 없이 조회): HTTP {anon.status_code}")
    auth = requests.get(f"https://api.github.com/repos/{repo}", headers=headers, timeout=30)
    say(f"[4] 레포 조회(토큰 사용): HTTP {auth.status_code}")

    if auth.status_code == 404 and anon.status_code == 404:
        raise ThreadsError(
            f"'{repo}' 레포를 찾을 수 없어요. ① 이름 철자(대소문자·하이픈) 확인 "
            "② 레포가 Private 이면 Public 으로 변경 (Settings → Danger Zone → Change visibility) "
            "③ 토큰 발급 시 이 레포를 선택했는지 확인")
    if auth.status_code != 200:
        raise ThreadsError(f"레포 조회 실패: {auth.status_code} {auth.text[:200]}")
    info = auth.json()
    if info.get("private") or anon.status_code != 200:
        raise ThreadsError(f"{repo} 가 Private 이에요. Threads 가 이미지를 읽으려면 Public 레포여야 해요.")
    perms = info.get("permissions") or {}
    say(f"[5] 이 토큰의 레포 권한: push={perms.get('push')} (쓰기 권한)")
    if perms and not perms.get("push"):
        raise ThreadsError(
            "토큰에 이 레포 쓰기 권한이 없어요. 토큰 설정에서 Repository access 에 "
            f"'{repo.split('/')[1]}' 를 선택하고, Permissions → Contents 를 'Read and write' 로 바꿔 주세요. "
            "(쓰기 권한이 없으면 GitHub 은 업로드 요청에 404 를 돌려줘요)")
    say(f"    기본 브랜치: {info.get('default_branch')}, 커밋 여부: {'비어 있음' if info.get('size', 0) == 0 else '있음'}")
    say("✅ GitHub 설정 정상")
    return info


_REPO_INFO = {}


def github_upload(path: Path, repo_path: str) -> str:
    """GitHub 레포에 파일 업로드 후 raw URL 반환. 레포는 반드시 Public 이어야 함."""
    token, repo, headers = _github_settings()
    api = f"https://api.github.com/repos/{repo}"
    if repo not in _REPO_INFO:
        _REPO_INFO[repo] = github_diagnose(verbose=False)
    info = _REPO_INFO[repo]
    branch = os.getenv("GITHUB_BRANCH", "").strip() or info.get("default_branch", "main")

    url = f"{api}/contents/{repo_path}"
    body = {
        "message": f"upload {repo_path}",
        "content": base64.b64encode(path.read_bytes()).decode(),
        "branch": branch,
    }
    existing = requests.get(url, headers=headers, params={"ref": branch}, timeout=30)
    if existing.status_code == 200:
        body["sha"] = existing.json()["sha"]  # 이미 있으면 덮어쓰기
    r = requests.put(url, headers=headers, json=body, timeout=120)
    if r.status_code in (404, 409, 422) and "sha" not in body:
        # 빈 레포(커밋 0개)면 브랜치 지정 없이 첫 커밋 생성
        body.pop("branch")
        r = requests.put(url, headers=headers, json=body, timeout=120)
    if r.status_code not in (200, 201):
        hint = ""
        if r.status_code in (403, 404):
            hint = " → 토큰 권한 Contents: Read and write 와 레포 선택을 확인하세요 (python check_github.py)"
        raise ThreadsError(f"GitHub 업로드 실패 ({path.name}): PUT {url} → {r.status_code} {r.text[:200]}{hint}")
    return f"https://raw.githubusercontent.com/{repo}/{branch}/{repo_path}"


def get_public_url(path: Path) -> str:
    """이미 올린 파일은 캐시된 URL을 재사용 (재시도 시 중복 업로드 방지)."""
    cache = _load_url_cache()
    if path.name in cache:
        return cache[path.name]
    host = (env_value("IMAGE_HOST") or "github").lower()
    if host == "github":
        url = github_upload(path, f"{os.getenv('GITHUB_PATH', 'cardnews').strip('/')}/{path.name}")
    elif host == "catbox":
        url = upload_to_catbox(path)
    else:
        url = upload_to_imgur(path)
    cache[path.name] = url
    _save_url_cache(cache)
    log(f"  업로드 완료 {path.name} → {url}")
    return url


# ─────────────────────────────────────────────
# 2) Threads API
# ─────────────────────────────────────────────
class ThreadsClient:
    def __init__(self, token=None, user_id=None):
        self.token = token or env_value("THREADS_ACCESS_TOKEN", "THREADS_ACCESS_TOKEN 이 .env 에 없습니다.")
        uid = os.getenv("THREADS_USER_ID", "").strip()
        self.user_id = user_id or (uid if uid.isdigit() else "me")

    def _req(self, method, path, **params):
        params["access_token"] = self.token
        url = f"{GRAPH}/{path}"
        for attempt in range(3):
            r = requests.request(method, url, params=params if method == "GET" else None,
                                 data=params if method == "POST" else None, timeout=60)
            if r.status_code == 200:
                return r.json()
            if r.status_code >= 500 and attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            raise ThreadsError(f"{method} {path} 실패: {r.status_code} {r.text[:500]}")

    def whoami(self):
        return self._req("GET", "me", fields="id,username")

    def wait_ready(self, container_id, timeout=300):
        """컨테이너 상태가 FINISHED 가 될 때까지 대기."""
        start = time.time()
        while time.time() - start < timeout:
            st = self._req("GET", container_id, fields="status,error_message")
            status = st.get("status")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise ThreadsError(f"컨테이너 {container_id} 상태 {status}: {st.get('error_message')}")
            time.sleep(5)
        raise ThreadsError(f"컨테이너 {container_id} 준비 시간 초과")

    def publish(self, creation_id):
        res = self._req("POST", f"{self.user_id}/threads_publish", creation_id=creation_id)
        return res["id"]

    def create_image_item(self, image_url):
        res = self._req("POST", f"{self.user_id}/threads",
                        media_type="IMAGE", image_url=image_url, is_carousel_item="true")
        return res["id"]

    def post_carousel(self, image_urls, text):
        if not 2 <= len(image_urls) <= 20:
            raise ThreadsError("캐러셀은 이미지 2~20장이어야 합니다.")
        children = []
        for i, url in enumerate(image_urls, 1):
            cid = self.create_image_item(url)
            log(f"  이미지 컨테이너 {i}/{len(image_urls)} 생성: {cid}")
            children.append(cid)
        for cid in children:
            self.wait_ready(cid)
        res = self._req("POST", f"{self.user_id}/threads",
                        media_type="CAROUSEL", children=",".join(children), text=text)
        carousel_id = res["id"]
        self.wait_ready(carousel_id)
        return self.publish(carousel_id)

    def post_text(self, text, reply_to_id=None):
        params = dict(media_type="TEXT", text=text)
        if reply_to_id:
            params["reply_to_id"] = reply_to_id
        res = self._req("POST", f"{self.user_id}/threads", **params)
        cid = res["id"]
        self.wait_ready(cid)
        return self.publish(cid)

    def get_permalink(self, media_id):
        try:
            return self._req("GET", media_id, fields="permalink").get("permalink")
        except ThreadsError:
            return None


# ─────────────────────────────────────────────
# 3) 세트 1개 발행
# ─────────────────────────────────────────────
def publish_set(set_data, dry_run=False, progress=None, on_progress=None):
    """progress: 이전에 중간 실패한 경우의 진행 상황 {post_id, reply_ids} → 이어서 게시."""
    progress = dict(progress or {"post_id": None, "reply_ids": []})
    save = on_progress or (lambda _p: None)
    png_dir = Path(os.getenv("PNG_DIR", BASE_DIR / "png"))
    if not png_dir.is_absolute():
        png_dir = BASE_DIR / png_dir
    reply_delay = int(os.getenv("REPLY_DELAY_SECONDS", "10"))

    images = [png_dir / name for name in set_data["images"]]
    ready_urls = set_data.get("image_urls") or []
    missing = [p.name for p in images if not p.exists()]
    if missing and len(ready_urls) != len(images):
        raise ThreadsError(f"PNG 파일 없음: {missing} (폴더: {png_dir})")
    for t in [set_data["text"], *set_data["replies"]]:
        if len(t) > 500:
            raise ThreadsError(f"500자 초과 텍스트: {t[:40]}...")

    log(f"세트 {set_data['set']} 발행 시작 — {set_data['title']}")
    if dry_run:
        log(f"  [DRY RUN] 이미지 {len(images)}장, 본문 {len(set_data['text'])}자, 댓글 {len(set_data['replies'])}개")
        for i, r in enumerate(set_data["replies"], 1):
            log(f"  [DRY RUN] {'  ' * (i - 1)}└ {r}")
        return {"post_id": "dry-run", "reply_ids": []}

    client = ThreadsClient()
    if progress["post_id"]:
        post_id = progress["post_id"]
        log(f"  본문은 이미 게시됨 ({post_id}) → 남은 댓글부터 이어서 게시")
    else:
        # upload_images.py 로 미리 올려둔 URL 이 있으면 그대로 사용
        if len(ready_urls) != len(images) and (env_value("IMAGE_HOST") or "github").lower() == "github":
            raise ThreadsError("이미지 URL 이 아직 없어요. 먼저 python upload_images.py 를 실행해 주세요.")
        urls = ready_urls if len(ready_urls) == len(images) else [get_public_url(p) for p in images]
        post_id = client.post_carousel(urls, set_data["text"])
        progress["post_id"] = post_id
        save(progress)
        log(f"  본문 게시 완료: {post_id} {client.get_permalink(post_id) or ''}")

    # 댓글 → 대댓글 → 대대댓글 ... (각 댓글은 바로 앞 댓글에 답글)
    reply_ids = progress["reply_ids"]
    parent = reply_ids[-1] if reply_ids else post_id
    for i, reply in enumerate(set_data["replies"], 1):
        if i <= len(reply_ids):
            continue
        time.sleep(reply_delay)
        rid = client.post_text(reply, reply_to_id=parent)
        log(f"  댓글 {i}/{len(set_data['replies'])} 게시: {rid}")
        reply_ids.append(rid)
        save(progress)
        parent = rid

    log(f"세트 {set_data['set']} 발행 완료")
    return {"post_id": post_id, "reply_ids": reply_ids}
