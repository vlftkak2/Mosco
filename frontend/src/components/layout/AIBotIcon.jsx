// AI 업무비서 챗봇 얼굴 (화면 오른쪽 가장자리 탭 · 네비 'AI 업무비서' 버튼 · 'AI 업무비서' 화면이 같이 쓴다). 색은 currentColor.
export default function AIBotIcon({ size = 24, stroke = 1.75, className }) {
  return <svg className={className} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={stroke}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M12 8V4H8" /><rect width="16" height="12" x="4" y="8" rx="2" /><path d="M2 14h2M20 14h2M15 13v2M9 13v2" />
  </svg>;
}
