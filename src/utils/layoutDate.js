/**
 * 阵型日期工具（「按日期展示」用）
 *
 * 日期来源有两种，优先第一种：
 *   1. publishDate —— 视频发布的日期（workflow 上站时写入，如 "2026-08-31"）
 *   2. createdAt   —— 没有 publishDate 时，回退用「添加这张图片的日期」
 */

const pad2 = (n) => String(n).padStart(2, '0');

/**
 * 取阵型用于分组的日期 key（YYYY-MM-DD）。
 * publishDate 优先，没有（或解析不了）则回退 createdAt 的本地日期。
 *
 * @param {Object} layout - 阵型数据
 * @returns {string} 'YYYY-MM-DD'，取不到返回 ''
 */
export function getLayoutDateKey(layout) {
  const pub = layout?.publishDate;
  if (typeof pub === 'string' && pub.trim()) {
    const m = pub.match(/(\d{4})\D+(\d{1,2})\D+(\d{1,2})/);
    if (m) return `${m[1]}-${pad2(m[2])}-${pad2(m[3])}`;
  }

  const created = layout?.createdAt;
  if (created) {
    const d = new Date(created);
    if (!Number.isNaN(d.getTime())) {
      return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
    }
  }
  return '';
}

/**
 * 'YYYY-MM-DD' → 页面上的日期标题（2026年8月31日）
 */
export function formatDateLabel(key) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key || '');
  if (!m) return '日期未知';
  return `${m[1]}年${Number(m[2])}月${Number(m[3])}日`;
}

/**
 * 从阵型标题里取「第几张图片」的序号。
 * 标题格式：2026.8.31.7 → 2026年8月31日的第 7 张图。
 * 取不到序号（老数据）返回大数，排在当天最后。
 */
export function getLayoutNumber(layout) {
  const title = (layout?.title || '').trim();
  const m = title.match(/^\d{4}[.\-年]\d{1,2}[.\-月]\d{1,2}(?:日)?[.\-_](\d+)$/);
  return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER;
}
