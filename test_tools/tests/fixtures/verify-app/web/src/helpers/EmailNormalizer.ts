// web/src/helpers/EmailNormalizer.ts
const FULL = "０１２３４５６７８９ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ";
const HALF = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";

export class EmailNormalizer {
  static normalize(value: string): string {
    let out = "";
    for (const ch of value) {
      const index = FULL.indexOf(ch);
      if (index >= 0) {
        out += HALF[index];
      } else if (ch === "＠") {
        out += "@";
      } else {
        out += ch;
      }
    }
    if (out !== out.trim()) {
      out = out.trim();
    }
    return out;
  }
}
