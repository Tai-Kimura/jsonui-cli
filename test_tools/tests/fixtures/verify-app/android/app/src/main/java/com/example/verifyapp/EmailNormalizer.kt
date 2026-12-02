package com.example.verifyapp

private const val FULL = "０１２３４５６７８９ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
private const val HALF = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

object EmailNormalizer {
    fun normalize(value: String): String {
        var out = ""
        for (ch in value) {
            val index = FULL.indexOf(ch)
            if (index >= 0) {
                out += HALF[index]
            } else if (ch == '＠') {
                out += "@"
            } else {
                out += ch
            }
        }
        if (out != out.trim()) {
            out = out.trim()
        }
        return out
    }
}
