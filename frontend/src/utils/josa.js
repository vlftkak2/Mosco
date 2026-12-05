// 안내 문구 조사: 앞 단어의 받침에 맞춰 '을/를', '은/는', '이/가', '과/와'를 붙인다.
// 예) withJosa('매출처', '을/를') → '매출처를', withJosa('매출일자, 매출처', '을/를') → '매출일자, 매출처를'

// 숫자로 끝나면 읽는 소리로 받침을 정한다 (0 영 · 1 일 · 3 삼 · 6 육 · 7 칠 · 8 팔 → 받침 있음)
const DIGIT_FINAL = { 0: true, 1: true, 2: false, 3: true, 4: false, 5: false, 6: true, 7: true, 8: true, 9: false };

function hasFinalConsonant(word) {
  const text = String(word ?? '').replace(/[\s)\]}'"’”.,·:;!?-]+$/u, '');
  const last = text.charAt(text.length - 1);
  if (!last) return false;
  const code = last.charCodeAt(0);
  if (code >= 0xac00 && code <= 0xd7a3) return (code - 0xac00) % 28 !== 0;
  if (/[0-9]/.test(last)) return DIGIT_FINAL[last];
  return false;
}

export function withJosa(word, pair) {
  const [withFinal, withoutFinal] = String(pair).split('/');
  return `${word}${hasFinalConsonant(word) ? withFinal : withoutFinal}`;
}
