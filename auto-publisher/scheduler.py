"""
매일 오전 9시에 카드뉴스 세트 1개를 순서대로(1→5) Threads에 발행.

사용법
  python scheduler.py --once        다음 세트 1개 발행 (Windows 작업 스케줄러가 매일 9시에 실행)
  python scheduler.py --loop        창을 켜 두면 매일 9시에 알아서 발행 (작업 스케줄러 대신)
  python scheduler.py --dry-run     실제 게시 없이 다음 세트 내용만 확인
  python scheduler.py --set 3       특정 세트 즉시 발행 (순서 상태는 바뀌지 않음)
  python scheduler.py --check       토큰·계정 확인
  python scheduler.py --status      진행 상황 보기
  python scheduler.py --reset       처음(세트 1)부터 다시
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

from publisher import BASE_DIR, ThreadsClient, ThreadsError, log, publish_set

CONTENT_FILE = BASE_DIR / "content.json"
STATE_FILE = BASE_DIR / "state.json"


def load_content():
    return json.loads(CONTENT_FILE.read_text(encoding="utf-8"))["sets"]


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"next_index": 0, "last_published_date": None, "in_progress": None, "history": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def run_next(dry_run=False):
    sets = load_content()
    state = load_state()
    today = dt.date.today().isoformat()
    loop = os.getenv("LOOP_SETS", "false").lower() == "true"

    if state["next_index"] >= len(sets):
        if not loop:
            log("5세트 모두 발행 완료. 더 발행할 세트가 없습니다. (다시 하려면 --reset)")
            return 0
        state["next_index"] = 0

    if not dry_run and state["last_published_date"] == today and not state.get("in_progress"):
        log(f"오늘({today})은 이미 발행했습니다. 건너뜀.")
        return 0

    set_data = sets[state["next_index"]]
    if dry_run:
        publish_set(set_data, dry_run=True)
        return 0

    def on_progress(p):
        state["in_progress"] = {"set": set_data["set"], **p}
        save_state(state)

    prev = state.get("in_progress")
    progress = prev if prev and prev.get("set") == set_data["set"] else None

    try:
        result = publish_set(set_data, progress=progress, on_progress=on_progress)
    except Exception as e:  # noqa: BLE001
        log(f"❌ 세트 {set_data['set']} 발행 실패: {e}")
        log("   같은 명령을 다시 실행하면 실패한 지점부터 이어서 게시합니다.")
        return 1

    state["history"].append({"set": set_data["set"], "date": today, **result})
    state["next_index"] += 1
    state["last_published_date"] = today
    state["in_progress"] = None
    save_state(state)
    return 0


def run_loop():
    hour, minute = map(int, os.getenv("POST_TIME", "09:00").split(":"))
    log(f"루프 모드 시작 — 매일 {hour:02d}:{minute:02d} 발행 (Ctrl+C 로 종료)")
    while True:
        now = dt.datetime.now()
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += dt.timedelta(days=1)
        log(f"다음 발행: {target:%Y-%m-%d %H:%M}")
        time.sleep((target - now).total_seconds())
        run_next()


def main():
    ap = argparse.ArgumentParser(description="SNS펌핑 카드뉴스 Threads 자동 발행")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--once", action="store_true")
    g.add_argument("--loop", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--set", type=int)
    g.add_argument("--check", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--reset", action="store_true")
    a = ap.parse_args()

    if a.check:
        me = ThreadsClient().whoami()
        print(f"✅ 토큰 정상 — @{me.get('username')} (user id: {me.get('id')})")
        print("   .env 의 THREADS_USER_ID 에 위 user id 를 넣어두세요.")
        return 0
    if a.status:
        s, sets = load_state(), load_content()
        print(f"발행 완료: {s['next_index']}/{len(sets)}세트, 마지막 발행일: {s['last_published_date']}")
        if s["next_index"] < len(sets):
            print(f"다음 발행: 세트 {sets[s['next_index']]['set']} — {sets[s['next_index']]['title']}")
        if s.get("in_progress"):
            print(f"⚠️ 중간 실패한 세트 있음: {s['in_progress']}")
        return 0
    if a.reset:
        save_state({"next_index": 0, "last_published_date": None, "in_progress": None, "history": []})
        print("처음(세트 1)부터 다시 시작하도록 초기화했습니다.")
        return 0
    if a.set:
        sets = {s["set"]: s for s in load_content()}
        if a.set not in sets:
            print(f"세트 번호는 {min(sets)}~{max(sets)} 입니다.")
            return 1
        publish_set(sets[a.set])
        return 0
    if a.loop:
        run_loop()
        return 0
    return run_next(dry_run=a.dry_run)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ThreadsError as e:
        log(f"❌ {e}")
        sys.exit(1)
