"""
카드뉴스 세트 1개(이미지 7장)를 인스타그램 캐러셀로 발행.
토큰 종류에 따라 자동으로 API 주소를 고름
  - EAA...  : 페이스북 페이지 방식 (graph.facebook.com). 페이지 액세스 토큰 권장(만료 없음)
  - IGAA... : 인스타그램 로그인 방식 (graph.instagram.com). 60일 토큰

필요한 환경변수 (GitHub Secrets)
  IG_ACCESS_TOKEN   (필수) 위 둘 중 하나
  IG_USER_ID        (선택) 인스타그램 비즈니스 계정 ID (숫자). 없으면 토큰으로 자동 조회

사용법
  python instagram.py --check       토큰·계정 확인
  python instagram.py --status      진행 상황
  python instagram.py --dry-run     실제 게시 없이 다음 세트 확인
  python instagram.py --once        다음 세트 1개 발행 (하루 1번)
  python instagram.py --set 3       특정 세트 즉시 발행 (순서 상태는 안 바뀜)
  python instagram.py --reset       세트 1부터 다시
  python instagram.py --reel        다음 세트 릴스 발행 (저녁 실행, 다음 날 아침 카드뉴스 예고)
  python instagram.py --reel --dry-run   릴스 미리보기
  python instagram.py --reel-test 1 세트 1 릴스 컨테이너만 만들어 처리 확인 (게시 안 함)
"""
import argparse
import datetime as dt
import json
import os
import sys
import time

import requests

from publisher import BASE_DIR, log

API_VERSION = os.getenv("IG_API_VERSION", "v27.0")
CONTENT_FILE = BASE_DIR / "content.json"
STATE_FILE = BASE_DIR / "ig_state.json"
REEL_STATE_FILE = BASE_DIR / "ig_reel_state.json"
CAPTION_LIMIT = 2200
HASHTAG_LIMIT = 5


class InstagramError(Exception):
    pass


class InstagramClient:
    def __init__(self):
        self.token = os.getenv("IG_ACCESS_TOKEN", "").strip()
        if not self.token:
            raise InstagramError("IG_ACCESS_TOKEN 이 없습니다. GitHub Secrets 에 등록해 주세요.")
        self.facebook = self.token.startswith("EAA")
        host = "graph.facebook.com" if self.facebook else "graph.instagram.com"
        self.graph = f"https://{host}/{API_VERSION}"
        uid = os.getenv("IG_USER_ID", "").strip()
        self.user_id = uid if uid.isdigit() else self.whoami()["user_id"]

    def _req(self, method, path, **params):
        params["access_token"] = self.token
        url = f"{self.graph}/{path}"
        for attempt in range(3):
            r = requests.request(method, url, params=params if method in ("GET", "DELETE") else None,
                                 data=params if method == "POST" else None, timeout=60)
            if r.status_code == 200:
                return r.json()
            if r.status_code >= 500 and attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            raise InstagramError(f"{method} {path} 실패: {r.status_code} {r.text[:500]}")

    def whoami(self):
        if not self.facebook:
            return self._req("GET", "me", fields="user_id,username,account_type")
        # 페이지 토큰: me = 페이지 / 사용자 토큰: me/accounts 의 페이지들
        me = self._req("GET", "me", fields="instagram_business_account{id,username}")
        pages = [me] if "instagram_business_account" in me else \
            self._req("GET", "me/accounts", fields="name,instagram_business_account{id,username}").get("data", [])
        for page in pages:
            ig = page.get("instagram_business_account")
            if ig:
                return {"user_id": ig["id"], "username": ig.get("username"), "account_type": "페이스북 페이지 연결"}
        raise InstagramError("페이스북 페이지에 연결된 인스타그램 계정을 찾지 못했습니다. "
                             "인스타 계정을 페이지에 연결했는지, 토큰 권한(instagram_basic, pages_show_list)을 확인해 주세요.")

    def publishing_limit(self):
        try:
            data = self._req("GET", f"{self.user_id}/content_publishing_limit", fields="quota_usage,config")
            return data.get("data", [{}])[0]
        except InstagramError:
            return {}

    def create_reel(self, video_url, caption):
        res = self._req("POST", f"{self.user_id}/media", media_type="REELS",
                        video_url=video_url, caption=caption, share_to_feed="true")
        cid = res["id"]
        log(f"  릴스 컨테이너 생성: {cid} (영상 처리 대기)")
        self.wait_ready(cid, timeout=600)
        return cid

    def wait_ready(self, container_id, timeout=300):
        start = time.time()
        while time.time() - start < timeout:
            status = self._req("GET", container_id, fields="status_code").get("status_code")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise InstagramError(f"컨테이너 {container_id} 상태 {status}")
            time.sleep(10)
        raise InstagramError(f"컨테이너 {container_id} 준비 시간 초과")

    def post_carousel(self, image_urls, caption):
        if not 2 <= len(image_urls) <= 10:
            raise InstagramError("인스타 캐러셀은 이미지 2~10장이어야 합니다.")
        children = []
        for i, url in enumerate(image_urls, 1):
            res = self._req("POST", f"{self.user_id}/media", image_url=url, is_carousel_item="true")
            log(f"  이미지 컨테이너 {i}/{len(image_urls)} 생성: {res['id']}")
            children.append(res["id"])
        for cid in children:
            self.wait_ready(cid)
        res = self._req("POST", f"{self.user_id}/media",
                        media_type="CAROUSEL", children=",".join(children), caption=caption)
        carousel_id = res["id"]
        self.wait_ready(carousel_id)
        return self._req("POST", f"{self.user_id}/media_publish", creation_id=carousel_id)["id"]

    def permalink(self, media_id):
        try:
            return self._req("GET", media_id, fields="permalink").get("permalink")
        except InstagramError:
            return None


def build_caption(set_data):
    ig = set_data["instagram"]
    tags = ig.get("hashtags", [])
    caption = ig["caption"].rstrip() + ("\n.\n.\n" + " ".join(tags) if tags else "")
    if len(caption) > CAPTION_LIMIT:
        raise InstagramError(f"세트 {set_data['set']} 캡션이 {CAPTION_LIMIT}자를 넘습니다 ({len(caption)}자).")
    if len(tags) > HASHTAG_LIMIT:
        raise InstagramError(f"세트 {set_data['set']} 해시태그가 {HASHTAG_LIMIT}개를 넘습니다.")
    return caption


def build_reel_caption(set_data):
    ig = set_data["instagram"]
    tags = ig.get("hashtags", [])[:HASHTAG_LIMIT]
    return ig["reel_caption"].rstrip() + ("\n.\n.\n" + " ".join(tags) if tags else "")


def load_reel_state():
    if REEL_STATE_FILE.exists():
        return json.loads(REEL_STATE_FILE.read_text(encoding="utf-8"))
    return {"history": []}


def run_reel(dry_run=False):
    """릴스는 다음 날 아침 카드뉴스의 예고편: 아직 안 올린 세트를 순서대로 하루 1개."""
    today = dt.date.today().isoformat()
    sets = load_sets()
    rstate = load_reel_state()
    if not dry_run and any(h.get("date") == today for h in rstate["history"]):
        log(f"[릴스] 오늘({today})은 이미 릴스를 올렸습니다. 건너뜀.")
        return 0
    done = {h["set"] for h in rstate["history"]}
    todo = [s for s in sets if s["set"] not in done]
    if not todo:
        log("[릴스] 모든 세트의 릴스를 올렸습니다. 새 세트를 추가해 주세요.")
        return 0
    set_data = todo[0]
    url = set_data["instagram"]["reel_video_url"]
    caption = build_reel_caption(set_data)
    log(f"[릴스] 세트 {set_data['set']} — {set_data['title']}")
    check_images([url])
    if dry_run:
        log(f"  [DRY RUN] 영상 주소 확인 완료, 캡션 {len(caption)}자")
        print("-" * 40 + "\n" + caption + "\n" + "-" * 40, flush=True)
        return 0
    c = InstagramClient()
    cid = c.create_reel(url, caption)
    media_id = c._req("POST", f"{c.user_id}/media_publish", creation_id=cid)["id"]
    link = c.permalink(media_id)
    log(f"  ✅ 릴스 게시 완료: {media_id} {link or ''}")
    rstate["history"].append({"set": set_data["set"], "date": today, "media_id": media_id, "permalink": link})
    REEL_STATE_FILE.write_text(json.dumps(rstate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


def load_sets():
    return json.loads(CONTENT_FILE.read_text(encoding="utf-8"))["sets"]


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"next_index": 0, "last_published_date": None, "history": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def check_images(urls):
    bad = []
    for u in urls:
        try:
            r = requests.head(u, timeout=20, allow_redirects=True)
            if r.status_code != 200:
                bad.append(f"{u} ({r.status_code})")
        except requests.RequestException as e:
            bad.append(f"{u} ({e.__class__.__name__})")
    if bad:
        raise InstagramError("열리지 않는 이미지 주소가 있습니다:\n  " + "\n  ".join(bad))


def publish_set(set_data, dry_run=False):
    urls = set_data["instagram"]["image_urls"]
    caption = build_caption(set_data)
    log(f"[인스타] 세트 {set_data['set']} — {set_data['title']}")
    check_images(urls)
    if dry_run:
        log(f"  [DRY RUN] 이미지 {len(urls)}장 확인 완료, 캡션 {len(caption)}자, "
            f"해시태그 {len(set_data['instagram'].get('hashtags', []))}개")
        print("-" * 40 + "\n" + caption + "\n" + "-" * 40, flush=True)
        return {"media_id": "dry-run"}
    client = InstagramClient()
    media_id = client.post_carousel(urls, caption)
    link = client.permalink(media_id)
    log(f"  ✅ 게시 완료: {media_id} {link or ''}")
    return {"media_id": media_id, "permalink": link}


def run_next(dry_run=False, catchup=False):
    sets, state = load_sets(), load_state()
    today = dt.date.today().isoformat()
    if state["next_index"] >= len(sets):
        log(f"[인스타] {len(sets)}세트 모두 발행 완료. 새 세트를 content.json 에 추가해 주세요.")
        return 0
    if not dry_run and not catchup and state["last_published_date"] == today:
        log(f"[인스타] 오늘({today})은 이미 발행했습니다. 건너뜀.")
        return 0
    set_data = sets[state["next_index"]]
    result = publish_set(set_data, dry_run=dry_run)
    if dry_run:
        return 0
    state["history"].append({"set": set_data["set"], "date": today, **result})
    state["next_index"] += 1
    state["last_published_date"] = today
    save_state(state)
    return 0


def main():
    ap = argparse.ArgumentParser(description="SNS펌핑 카드뉴스 인스타그램 자동 발행")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--once", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--set", type=int)
    g.add_argument("--check", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--reset", action="store_true")
    g.add_argument("--reel-test", type=int)
    g.add_argument("--repost-reel", type=int, help="세트 N 릴스를 지우고 다시 올림 (기존 게시물은 ig_reel_state 기록 기준)")
    ap.add_argument("--reel", action="store_true")
    ap.add_argument("--catchup", action="store_true", help="밀린 세트 따라잡기: 오늘 이미 올렸어도 다음 세트를 올림")
    a = ap.parse_args()

    if a.reel:
        return run_reel(dry_run=a.dry_run)
    if a.repost_reel:
        n = a.repost_reel
        st = {s["set"]: s for s in load_sets()}[n]
        rstate = load_reel_state()
        old = [h for h in rstate["history"] if h["set"] == n]
        c = InstagramClient()
        for h in old:
            try:
                c._req("DELETE", h["media_id"])
                log(f"[릴스] 기존 세트 {n} 릴스 삭제: {h['media_id']}")
            except InstagramError:
                try:
                    c._req("GET", h["media_id"], fields="id")
                except InstagramError:
                    log(f"[릴스] 기존 세트 {n} 릴스는 이미 지워져 있음: {h['media_id']}")
                    continue
                raise InstagramError(f"기존 세트 {n} 릴스({h.get('permalink')})를 API로 지울 수 없어요. "
                                     "인스타 앱에서 직접 삭제한 뒤 다시 실행해 주세요.")
        cid = c.create_reel(st["instagram"]["reel_video_url"], build_reel_caption(st))
        media_id = c._req("POST", f"{c.user_id}/media_publish", creation_id=cid)["id"]
        link = c.permalink(media_id)
        log(f"  ✅ 세트 {n} 릴스 다시 게시: {media_id} {link or ''}")
        date = old[0]["date"] if old else dt.date.today().isoformat()
        rstate["history"] = [h for h in rstate["history"] if h["set"] != n] + [
            {"set": n, "date": date, "media_id": media_id, "permalink": link}]
        rstate["history"].sort(key=lambda h: h["set"])
        REEL_STATE_FILE.write_text(json.dumps(rstate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0
    if a.reel_test:
        st = {s["set"]: s for s in load_sets()}[a.reel_test]
        c = InstagramClient()
        cid = c.create_reel(st["instagram"]["reel_video_url"], build_reel_caption(st))
        print(f"✅ 세트 {a.reel_test} 릴스 영상 처리 완료 (컨테이너 {cid}). 게시는 하지 않았어요.")
        return 0

    if a.check:
        c = InstagramClient()
        me = c.whoami()
        print(f"✅ 토큰 정상 — @{me.get('username')} ({me.get('account_type')}, id: {c.user_id})")
        if c.facebook:
            try:
                info = c._req("GET", "debug_token", input_token=c.token).get("data", {})
                exp = info.get("expires_at", 0)
                print(f"   토큰 종류: {info.get('type')}, 만료: {'없음' if not exp else dt.datetime.fromtimestamp(exp)}")
                print(f"   권한: {', '.join(info.get('scopes', []))}")
            except InstagramError as e:
                print(f"   (토큰 정보 확인 실패: {e})")
        lim = c.publishing_limit()
        if lim:
            print(f"   최근 24시간 API 게시 수: {lim.get('quota_usage')}")
        return 0
    if a.status:
        s, sets = load_state(), load_sets()
        print(f"[인스타] 발행 완료: {s['next_index']}/{len(sets)}세트, 마지막 발행일: {s['last_published_date']}")
        if s["next_index"] < len(sets):
            nxt = sets[s["next_index"]]
            print(f"[인스타] 다음 발행: 세트 {nxt['set']} — {nxt['title']}")
        return 0
    if a.reset:
        save_state({"next_index": 0, "last_published_date": None, "history": []})
        print("[인스타] 세트 1부터 다시 시작하도록 초기화했습니다.")
        return 0
    if a.set:
        sets = {s["set"]: s for s in load_sets()}
        if a.set not in sets:
            print(f"세트 번호는 {min(sets)}~{max(sets)} 입니다.")
            return 1
        publish_set(sets[a.set])
        return 0
    return run_next(dry_run=a.dry_run, catchup=a.catchup)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except InstagramError as e:
        log(f"❌ {e}")
        sys.exit(1)
