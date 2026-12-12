# ai-office-relay

FastAPI 기반의 'AI 비서실' 릴레이 서버입니다. (Render 배포용)

## 주요 기능
- **인증**: Google OAuth ID 토큰 검증(HMAC 세션 토큰 발급) 및 X-API-Key 헤더 인증
- **회의 릴레이**: 메타 뮤즈 ↔ 피클 AI 간 4·6·8턴 자동 릴레이 회의
- **무한 루프 방지**: 턴 상한(1, 4, 6, 8), 중복 회의 방지, 중복 답변 방지, Rate Limit(분당 60회)

## 환경 변수 (Render 설정)
- `RELAY_SHARED_KEY`: 금고에서 생성된 32자 공유 키
- `GOOGLE_CLIENT_ID`: Google Cloud OAuth 클라이언트 ID
- `ALLOWED_EMAILS`: 접속을 허용할 사용자 이메일 (쉼표 구분)
- `ALLOWED_ORIGINS`: 대시보드 URL (GitHub Pages 등)
