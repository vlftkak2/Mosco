// 준비 중 화면 (2026-12-06 메뉴 개편 2단계): 공지사항.
// 메뉴 자리와 권한(MenuID)만 먼저 만들고, 화면 내용은 기능을 만들 때 채운다.
import { Box, Paper } from '@mantine/core';
import ErpBreadcrumb from '../../components/common/ErpBreadcrumb';
import sharedClasses from '../../styles/pages/ManagementShared.module.css';
import classes from '../../styles/pages/ComingSoon.module.css';

export default function ComingSoon({ parent, title }) {
  return (
    <Box className={`${sharedClasses.pageShell} ${classes.page}`}>
      <ErpBreadcrumb parent={parent} current={title} />
      <Paper className={classes.panel} withBorder>
        <p className={classes.title}>준비 중인 화면입니다</p>
        <p className={classes.text}>{title} 화면은 곧 열릴 예정입니다.</p>
      </Paper>
    </Box>
  );
}
