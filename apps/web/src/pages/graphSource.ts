/**
 * 出处回看的定位推导（文档 F14 / 迁移计划 A-6）。
 *
 * 刻意做成纯函数模块：页号/段号的 0 起→1 起换算、纯文本按空行切段、
 * 文本片段高亮串的生成都是最容易写错的地方，必须能脱离 React 单测。
 *
 * 服务端 `GraphQuoteOut` 的 `page` / `para` 都是 **0 起**：
 * - `page` 是 `TextBlock.page`（PDF 页序；txt/md 恒 0）；
 * - `para` 是引文命中的版面块序号（txt/md 即「第几段」）。
 * 视觉通道 / 旧数据两者都可能是 null，展示必须降级而不报错。
 */

/** txt/md 没有页概念（服务端 `TxtParser` 恒 `page=0`），只用段号定位。 */
export function isTextSource(fileName: string | null | undefined): boolean {
  if (!fileName) return false;
  const dot = fileName.lastIndexOf(".");
  if (dot < 0) return false;
  const ext = fileName.slice(dot + 1).toLowerCase();
  return ext === "txt" || ext === "md";
}

/**
 * 出处标注文案。入参都是 0 起，展示一律 +1。
 *
 * - 有页号的二进制（PDF / 图片）：「第 N 页」，有段号再补「· 第 M 段」；
 * - 纯文本：没有页号，只显示「第 M 段」；
 * - 两者都缺（视觉通道 / 旧数据）：返回空串，由调用方显示通用文案。
 */
export function sourceLocationText(
  page: number | null | undefined,
  para: number | null | undefined,
  textSource: boolean,
): string {
  const pageText = !textSource && page != null ? `第 ${page + 1} 页` : "";
  const paraText = para != null ? `第 ${para + 1} 段` : "";
  if (pageText && paraText) return `${pageText} · ${paraText}`;
  return pageText || paraText;
}

/** 与服务端 `TxtParser._PARA_SPLIT = re.compile(r"\n\s*\n")` 同规则。 */
export function splitTextParagraphs(text: string): string[] {
  return text
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n")
    .split(/\n\s*\n/)
    .map((s) => s.trim())
    .filter(Boolean);
}

const FRAGMENT_CHARS = 40;

/**
 * 用引文命中段生成浏览器文本片段（Text Fragment）定位串 `#:~:text=`。
 *
 * PDF 查看器不支持块级高亮，只能靠 `#page=N`；纯文本走 blob + iframe，
 * Chromium / WebView2 认 `#:~:text=`，把命中段标黄。取段首有限字符，
 * 避免整段过长把 URL 撑爆；`-` 在 Text Fragment 语法里是范围符，显式编码掉。
 *
 * `para` 越界 / 段为空时返回 null —— 调用方降级为「只打开原文，不高亮」。
 */
export function textFragmentForPara(text: string, para: number | null | undefined): string | null {
  if (para == null || para < 0) return null;
  const paragraphs = splitTextParagraphs(text);
  const target = paragraphs[para];
  if (!target) return null;
  const head = target.slice(0, FRAGMENT_CHARS);
  const encoded = encodeURIComponent(head).replace(/-/g, "%2D");
  return `#:~:text=${encoded}`;
}

/** 原文预览 URL：PDF 用页号片段，纯文本用命中段的文本片段。 */
export function sourcePreviewUrl(
  blobUrl: string,
  fileName: string | null | undefined,
  page: number | null | undefined,
  para: number | null | undefined,
  rawText: string | null,
): string {
  if (isTextSource(fileName)) {
    const fragment = rawText != null ? textFragmentForPara(rawText, para) : null;
    return fragment ? `${blobUrl}${fragment}` : blobUrl;
  }
  return page != null ? `${blobUrl}#page=${page + 1}` : blobUrl;
}
