import Foundation

private let FULL = Array("０１２３４５６７８９ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ")
private let HALF = Array("0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")

enum EmailNormalizer {
    static func normalize(_ value: String) -> String {
        var out = ""
        for ch in value {
            if let index = FULL.firstIndex(of: ch) {
                out.append(HALF[index])
            } else if ch == "＠" {
                out += "@"
            } else {
                out.append(ch)
            }
        }
        if out != out.trimmingCharacters(in: .whitespacesAndNewlines) {
            out = out.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        return out
    }
}
