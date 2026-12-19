import { describe, expect, it } from "vitest";
import {
  isTextSource,
  sourceLocationText,
  sourcePreviewUrl,
  splitTextParagraphs,
  textFragmentForPara,
} from "../src/pages/graphSource";

describe("出处标注文案（F14 / A-6）", () => {
  it("PDF 有坐标时显示第 N 页 · 第 M 段（0 起转 1 起）", () => {
    expect(sourceLocationText(2, 3, false)).toBe("第 3 页 · 第 4 段");
  });

  it("只有页号时降级为第 N 页（视觉通道 / 跨块定位不到）", () => {
    expect(sourceLocationText(0, null, false)).toBe("第 1 页");
  });

  it("纯文本不显示无意义的第 1 页，只显示段号", () => {
    expect(sourceLocationText(0, 4, true)).toBe("第 5 段");
  });

  it("坐标全缺时返回空串，由调用方显示通用文案", () => {
    expect(sourceLocationText(null, null, false)).toBe("");
    expect(sourceLocationText(undefined, undefined, true)).toBe("");
  });

  it("按扩展名识别纯文本，大小写与空值都安全", () => {
    expect(isTextSource("a.TXT")).toBe(true);
    expect(isTextSource("notes.md")).toBe(true);
    expect(isTextSource("paper.pdf")).toBe(false);
    expect(isTextSource(null)).toBe(false);
  });
});

describe("纯文本分段与片段高亮", () => {
  const text = "第一段内容。\r\n\r\n第二段是引文所在。\r\n\r\n第三段收尾。";

  it("按空行切段并归一化换行（与服务端 TxtParser 同规则）", () => {
    expect(splitTextParagraphs(text)).toEqual(["第一段内容。", "第二段是引文所在。", "第三段收尾。"]);
  });

  it("命中段生成 text fragment，段首字符被 URL 编码", () => {
    const frag = textFragmentForPara(text, 1);
    expect(frag).toContain("#:~:text=");
    expect(decodeURIComponent(frag!.slice("#:~:text=".length))).toBe("第二段是引文所在。");
  });

  it("段号越界 / 缺失时返回 null，不生成空高亮", () => {
    expect(textFragmentForPara(text, 9)).toBeNull();
    expect(textFragmentForPara(text, null)).toBeNull();
  });
});

describe("原文预览 URL 拼接", () => {
  it("PDF 用 #page=N（1 起）", () => {
    expect(sourcePreviewUrl("blob:x", "a.pdf", 2, 3, null)).toBe("blob:x#page=3");
  });

  it("纯文本用命中段 fragment，无命中时只开原文", () => {
    const text = "甲段。\n\n乙段内容。";
    expect(sourcePreviewUrl("blob:x", "a.txt", 0, 1, text)).toContain("#:~:text=");
    expect(sourcePreviewUrl("blob:x", "a.txt", 0, 9, text)).toBe("blob:x");
    expect(sourcePreviewUrl("blob:x", "a.txt", 0, 1, null)).toBe("blob:x");
  });

  it("图片等无页号二进制不高亮", () => {
    expect(sourcePreviewUrl("blob:x", "scan.png", null, null, null)).toBe("blob:x");
  });
});
