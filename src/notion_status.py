"""노션 허브 페이지 최상단 콜아웃에 마지막 실행 상태를 기록한다.

배포가 끝난 뒤 워크플로 마지막 단계에서 `python -m src.notion_status` 로 실행된다.
수집 단계가 남긴 run_status.json 과 배포 결과(DEPLOY_OK)를 합쳐 기록한다.
실패해도 수집·배포를 막지 않는다(부가 기능). 토큰이 없으면 조용히 건너뛴다.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
TIMEOUT = 20
ROOT = Path(__file__).parent.parent
STATUS_FILE = ROOT / "run_status.json"


def build_status(accounts: list[dict], generated_at: datetime) -> tuple[str, str]:
    """(아이콘, 한 줄 상태 문장) 반환.

    이번 실행에서 갱신된 계정 = fetched_at 이 generated_at 과 같은 시각인 계정.
    실패 계정은 이전 데이터를 유지하므로 시각이 다르거나 없다.
    """
    ok, failed = [], []
    for a in accounts:
        fetched = a.get("fetched_at")
        same = False
        if fetched:
            try:
                same = datetime.fromisoformat(fetched) == generated_at
            except ValueError:
                same = False
        (ok if same else failed).append(a.get("brand") or a.get("username"))

    stamp = generated_at.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    total = len(accounts)
    posts = sum(len(a.get("posts", [])) for a in accounts)

    if not failed:
        return "✅", f"{stamp} 갱신 완료 · {total}개 계정 · 게시물 {posts:,}개"
    if not ok:
        return "🚨", (f"{stamp} 갱신 실패 · 0/{total}개 계정 "
                      f"— 토큰 만료 또는 권한 문제일 수 있습니다 (화면은 이전 데이터)")
    names = ", ".join(failed)
    return "⚠️", (f"{stamp} 갱신 · {len(ok)}/{total}개 계정 성공 "
                  f"— 실패: {names} (해당 계정은 이전 데이터)")


def resolve_status(status: dict | None, deploy_ok: bool,
                   now: datetime) -> tuple[str, str]:
    """수집 결과(status)에 배포 결과를 반영한 최종 (아이콘, 문장).

    status 가 없으면 수집 단계 자체가 중단된 것으로 본다.
    """
    if status is None:
        stamp = now.astimezone(KST).strftime("%Y-%m-%d %H:%M")
        return "🚨", f"{stamp} 실행 실패 — 수집 단계에서 중단 (화면은 이전 데이터)"
    icon, text = status["icon"], status["text"]
    if deploy_ok:
        return icon, text
    # 화면이 바뀌지 않았으므로 '갱신 완료'라고 쓰지 않는다
    text = text.replace("갱신 완료", "수집 완료")
    return ("🚨" if icon == "🚨" else "⚠️"), (
        f"{text} · 대시보드 배포 실패 — 화면은 이전 데이터, 다음 실행 때 자동 복구")


def update_callout(token: str, page_id: str, icon: str, text: str) -> bool:
    """페이지의 첫 콜아웃 블록을 갱신. 성공 시 True."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
        "Content-Type": "application/json",
    }
    try:
        resp = requests.get(f"{API}/blocks/{page_id}/children",
                            headers=headers, params={"page_size": 100},
                            timeout=TIMEOUT)
        if resp.status_code != 200:
            log.warning("노션 블록 조회 실패 (%s): %s", resp.status_code, resp.text[:200])
            return False
        block_id = next((b["id"] for b in resp.json().get("results", [])
                         if b.get("type") == "callout"), None)
        if not block_id:
            log.warning("노션 페이지에 콜아웃 블록이 없습니다 — 상태 기록 건너뜀")
            return False

        body = {"callout": {
            "rich_text": [{"type": "text", "text": {"content": text[:2000]}}],
            "icon": {"type": "emoji", "emoji": icon},
        }}
        resp = requests.patch(f"{API}/blocks/{block_id}", headers=headers,
                              json=body, timeout=TIMEOUT)
        if resp.status_code != 200:
            log.warning("노션 콜아웃 갱신 실패 (%s): %s", resp.status_code, resp.text[:200])
            return False
        return True
    except requests.RequestException:
        log.exception("노션 상태 기록 중 네트워크 오류")
        return False


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from src.collect import load_config

    status = None
    if STATUS_FILE.exists():
        status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    deploy_ok = os.environ.get("DEPLOY_OK") == "true"
    icon, text = resolve_status(status, deploy_ok, datetime.now(KST))
    print(f"최종 상태: {icon} {text}")

    token = os.environ.get("NOTION_TOKEN")
    page_id = load_config(ROOT / "config.yaml").get("notion", {}).get("hub_page_id")
    if not (token and page_id):
        print("NOTION_TOKEN 또는 hub_page_id 없음 — 노션 상태 기록 건너뜀")
    elif update_callout(token, page_id, icon, text):
        print("노션 상태 콜아웃 갱신 완료")
    return 0  # 부가 기능 — 워크플로를 실패시키지 않는다


if __name__ == "__main__":
    sys.exit(main())
