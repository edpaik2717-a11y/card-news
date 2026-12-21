# card-news

## 인스타그램 자동발행

- 워크플로우: `.github/workflows/instagram.yml` — 매일 오전 9시 10분(KST) 카드뉴스 캐러셀(7장), 오후 7시 릴스(다음 날 아침 카드뉴스 예고, `reels/set{N}_reel.mp4`)
- 코드: `auto-publisher/instagram.py` (EAA 페이지 토큰이면 graph.facebook.com, IGAA 토큰이면 graph.instagram.com 자동 선택)
- 이미지: `cardnews/set{N}_slide{NN}.jpg` (인스타는 JPG만 지원. PNG와 같은 이름으로 함께 올리기)
- 캡션·해시태그: `content.json` 각 세트의 `instagram` 항목
- 발행 상태: `auto-publisher/ig_state.json`
- 필요한 Secrets: `IG_ACCESS_TOKEN` (필수), `IG_USER_ID` (선택), `GH_PAT` (선택, 토큰 자동 갱신)

## Threads 글쓰기 규칙
- Threads 본문은 텍스트 전용으로 발행 (이미지 첨부 없음, `publisher.py`)
- 첫 줄: 숫자가 들어간 경험담 ("영상 30개째, 평균 조회수 80.")
- 반말, 3~8줄, 한 줄 20자 이내
- 본문에는 snspumping.com 링크 없음. 링크는 마지막 댓글에만
- 마지막 줄: 열린 질문 또는 키워드 댓글 유도 ("댓글에 '쇼츠' 남겨줘.")
- 자세한 이야기는 댓글 체인으로
