import { Table } from '@mantine/core';

// 조회 표(현황 화면) 본문 행 · 칸을 가볍게 그린다.
// 겉모양은 <Table withColumnBorders highlightOnHover> 안의 <Table.Tr> · <Table.Td> 와 똑같다 (같은 Mantine 클래스 · data 속성).
// 다만 칸마다 Mantine 부품(Box · 표 context 읽기 · 스타일 계산)을 만들지 않아, 50행 × 26칸을 그릴 때 훨씬 빠르다.
//  → 페이지를 넘길 때 화면이 바로 바뀐다. (기초재고 등록 GridCell 과 같은 방식)
// ta: Mantine Table.Td 의 ta(text-align) 와 같은 뜻 ('left' | 'center' | 'right')
const TD_CLASS = `${Table.classes.td} mantine-Table-td`;
const TR_CLASS = `${Table.classes.tr} mantine-Table-tr`;

export function FastTd({ ta, className, style, children, ...props }) {
  return <td {...props} className={className ? `${TD_CLASS} ${className}` : TD_CLASS} data-with-column-border="true"
    style={ta ? { ...style, textAlign: ta } : style}>{children}</td>;
}

export function FastTr({ className, children, ...props }) {
  return <tr {...props} className={className ? `${TR_CLASS} ${className}` : TR_CLASS} data-with-row-border="true" data-hover="true">{children}</tr>;
}
