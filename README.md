# card-news

## 인스타그램 자동발행

- 워크플로우: `.github/workflows/instagram.yml` — 매일 오전 9시 10분(KST) 카드뉴스 캐러셀(7장), 오후 8시 릴스(다음 날 아침 카드뉴스 예고, `reels/set{N}_reel.mp4`)
- 코드: `auto-publisher/instagram.py` (EAA 페이지 토큰이면 graph.facebook.com, IGAA 토큰이면 graph.instagram.com 자동 선택)
- 이미지: `cardnews/set{N}_slide{NN}.jpg` (인스타는 JPG만 지원. PNG와 같은 이름으로 함께 올리기)
- 캡션·해시태그: `content.json` 각 세트의 `instagram` 항목
- 발행 상태: `auto-publisher/ig_state.json`
- 필요한 Secrets: `IG_ACCESS_TOKEN` (필수), `IG_USER_ID` (선택), `GH_PAT` (선택, 토큰 자동 갱신)

## Threads 글쓰기 규칙
- 한 줄에 짧은 구절 하나 (15자 안팎), 생각이 바뀌면 빈 줄
- 본문은 12줄 안팎으로 짧게. 자세한 이야기는 댓글 체인으로
