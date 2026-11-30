package app.codedamgi

private val SHARP = arrayOf("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
private val FLAT = arrayOf("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
private val PC = (SHARP.withIndex().map { it.value to it.index } + FLAT.withIndex().map { it.value to it.index }).toMap()

private fun splitRoot(s: String): Pair<String, String> {
    val n = if (s.length > 1 && (s[1] == '#' || s[1] == 'b')) 2 else 1
    return s.take(n) to s.drop(n)
}

/** Shift a chord label ("Bbm7/F") by n semitones; engine spelling (Eb, Ab, Bb, C#, F#) is kept. */
fun transpose(label: String, n: Int): String {
    if (n % 12 == 0 || label == "N") return label
    val main = label.substringBefore('/')
    val bass = label.substringAfter('/', "")
    fun shift(note: String): String {
        val pc = PC[note] ?: return note
        val t = Math.floorMod(pc + n, 12)
        return chordengine.ChordEngine.NOTE_NAMES[t]
    }
    val (r, q) = splitRoot(main)
    val out = shift(r) + q
    return if (bass.isEmpty()) out else out + "/" + shift(bass)
}

fun displayChord(label: String) = if (label == "N") "–" else label
