package chordengine

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer
import kotlin.math.exp
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min

data class ChordSegment(val start: Double, val end: Double, val chord: String)

data class Analysis(val duration: Double, val key: String, val chords: List<ChordSegment>) {
    fun toJson(): String = buildString {
        append("{\"duration\":").append(r3(duration)).append(",\"key\":\"").append(key).append("\",\"chords\":[")
        chords.forEachIndexed { i, c ->
            if (i > 0) append(',')
            append("{\"start\":").append(r3(c.start)).append(",\"end\":").append(r3(c.end))
                .append(",\"chord\":\"").append(c.chord).append("\"}")
        }
        append("]}")
    }

    companion object {
        private fun r3(x: Double) = String.format(java.util.Locale.US, "%.3f", x)

        fun fromJson(s: String): Analysis {
            val dur = Regex("\"duration\":([0-9.]+)").find(s)!!.groupValues[1].toDouble()
            val key = Regex("\"key\":\"([^\"]*)\"").find(s)!!.groupValues[1]
            val chords = Regex("\\{\"start\":([0-9.]+),\"end\":([0-9.]+),\"chord\":\"([^\"]*)\"\\}")
                .findAll(s).map { ChordSegment(it.groupValues[1].toDouble(), it.groupValues[2].toDouble(), it.groupValues[3]) }
                .toList()
            return Analysis(dur, key, chords)
        }
    }
}

/**
 * On-device port of chordengine.analyze (BTC backend), see engine/chordengine in the repo.
 * Differences from the Python engine: no harmonic/percussive split and no beat tracking;
 * the decoder runs on the BTC frame grid (~0.09 s) and the bass note comes from the low
 * bins of the same CQT. On 야경 this scores 70.4% exact vs 72.4% for the Python engine.
 *
 * @param largeModel ONNX bytes of btc_large (170 chords), @param majminModel btc_majmin (25).
 */
class ChordEngine(largeModel: ByteArray, majminModel: ByteArray) : AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val large: OrtSession = env.createSession(largeModel, OrtSession.SessionOptions())
    private val majmin: OrtSession = env.createSession(majminModel, OrtSession.SessionOptions())

    override fun close() {
        large.close(); majmin.close()
    }

    /** y: mono samples at [sampleRate]. progress: 0..1. */
    fun analyze(y: FloatArray, sampleRate: Int, progress: ((Float) -> Unit)? = null): Analysis {
        val x = Resampler.resample(y, sampleRate, Cqt.SR)
        progress?.invoke(0.05f)
        val (nfr, cqt) = Cqt.compute(x) { progress?.invoke(0.05f + 0.75f * it) }
        val pl = probs(large, cqt, nfr, 170)
        progress?.invoke(0.9f)
        val pm = probs(majmin, cqt, nfr, 25)
        progress?.invoke(0.95f)
        return decode(x.size.toDouble() / Cqt.SR, nfr, cqt, pl, pm)
    }

    private fun probs(sess: OrtSession, cqt: FloatArray, nfr: Int, nOut: Int): Array<FloatArray> {
        val nb = Cqt.N_BINS
        val chunks = (nfr + T - 1) / T
        val feat = FloatArray(chunks * T * nb)   // zero padded like the Python code
        for (i in 0 until nfr * nb) feat[i] = ((ln(cqt[i] + 1e-6) - MEAN) / STD).toFloat()
        val out = Array(nfr) { FloatArray(nOut) }
        for (c in 0 until chunks) {
            val buf = FloatBuffer.wrap(feat, c * T * nb, T * nb).slice()
            OnnxTensor.createTensor(env, buf, longArrayOf(1, T.toLong(), nb.toLong())).use { t ->
                sess.run(mapOf(sess.inputNames.first() to t)).use { res ->
                    @Suppress("UNCHECKED_CAST")
                    val logits = (res[0].value as Array<Array<FloatArray>>)[0]
                    for (j in 0 until T) {
                        val f = c * T + j
                        if (f >= nfr) break
                        val l = logits[j]
                        var m = Float.NEGATIVE_INFINITY
                        for (v in l) m = max(m, v)
                        var s = 0.0
                        for (k in 0 until nOut) s += exp((l[k] - m).toDouble())
                        for (k in 0 until nOut) out[f][k] = (exp((l[k] - m).toDouble()) / s).toFloat()
                    }
                }
            }
        }
        return out
    }

    companion object {
        const val T = 108
        const val MEAN = -2.2279878897355596
        const val STD = 1.7191329394436938
        const val FRAME_SEC = 10.0 / 108
        const val STAY = 0.85
        const val MAJMIN_W = 0.5
        const val SLASH_MIN = 0.8
        const val SLASH_ROOT_MAX = 0.3
        const val MIN_SEGMENT = 0.45

        val NOTE_NAMES = arrayOf("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
        private val QUALITIES = arrayOf("min", "maj", "dim", "aug", "min6", "maj6", "min7", "minmaj7",
            "maj7", "7", "dim7", "hdim7", "sus2", "sus4")
        // BTC quality -> label suffix (folded vocabulary, like btc_full_vocab=False)
        private val SUFFIX = mapOf("maj" to "", "min" to "m", "7" to "7", "maj7" to "maj7", "min7" to "m7",
            "sus4" to "sus4", "sus2" to "", "maj6" to "", "min6" to "m", "dim" to "dim", "aug" to "",
            "dim7" to "dim", "hdim7" to "m7b5", "minmaj7" to "m")
        private val MAJOR_PROFILE = doubleArrayOf(6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
        private val MINOR_PROFILE = doubleArrayOf(6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)

        private class States(val labels: List<String>, val roots: IntArray, val largeTo: IntArray, val family: IntArray)

        private val STATES: States by lazy {
            val labels = ArrayList<String>()
            val roots = ArrayList<Int>()
            val index = HashMap<String, Int>()
            val largeTo = IntArray(170)
            for (k in 0 until 170) {
                val (lab, r) = if (k < 168) NOTE_NAMES[k / 14] + SUFFIX.getValue(QUALITIES[k % 14]) to k / 14
                else "N" to -1
                largeTo[k] = index.getOrPut(lab) { labels.add(lab); roots.add(r); labels.size - 1 }
            }
            val family = IntArray(labels.size) { j ->
                val r = roots[j]
                if (r < 0) 24 else {
                    val q = labels[j].substring(NOTE_NAMES[r].length)
                    val minor = (q.startsWith("m") && !q.startsWith("maj")) || q.startsWith("dim")
                    2 * r + if (minor) 1 else 0
                }
            }
            States(labels, roots.toIntArray(), largeTo, family)
        }

        /** Same as analyze._viterbi: scores[step][state]. */
        fun viterbi(scores: Array<DoubleArray>, stay: Double): IntArray {
            val nSteps = scores.size
            if (nSteps == 0) return IntArray(0)
            val nStates = scores[0].size
            val logStay = ln(stay)
            val logMove = ln((1 - stay) / (nStates - 1))
            var delta = scores[0].copyOf()
            val back = Array(nSteps) { IntArray(nStates) }
            for (t in 1 until nSteps) {
                var best = 0
                for (s in 1 until nStates) if (delta[s] > delta[best]) best = s
                val move = delta[best] + logMove
                val nd = DoubleArray(nStates)
                for (s in 0 until nStates) {
                    val st = delta[s] + logStay
                    if (st >= move) { back[t][s] = s; nd[s] = st + scores[t][s] }
                    else { back[t][s] = best; nd[s] = move + scores[t][s] }
                }
                delta = nd
            }
            val path = IntArray(nSteps)
            var b = 0
            for (s in 1 until nStates) if (delta[s] > delta[b]) b = s
            path[nSteps - 1] = b
            for (t in nSteps - 1 downTo 1) path[t - 1] = back[t][path[t]]
            return path
        }

        fun isChordTone(label: String, root: Int, pc: Int): Boolean {
            val q = label.substring(NOTE_NAMES[root].length)
            val third = if ((q.startsWith("m") && !q.startsWith("maj")) || q.startsWith("dim")) 3 else 4
            var tones = mutableSetOf(0, third, 7)
            if ('7' in q) tones.add(if ("maj7" in q) 11 else 10)
            if (q.startsWith("sus4")) tones = mutableSetOf(0, 5, 7)
            return Math.floorMod(pc - root, 12) in tones
        }

        /** Fold CQT bins lo..hi (bin k = C1 + k/2 semitones) into a max-normalised chroma per frame. */
        private fun chroma(cqt: FloatArray, nfr: Int, lo: Int, hi: Int): Array<DoubleArray> = Array(nfr) { f ->
            val ch = DoubleArray(12)
            for (k in lo..hi) {
                val v = cqt[f * Cqt.N_BINS + k].toDouble()
                if (k % 2 == 0) ch[(k / 2) % 12] += v
                else { ch[(k / 2) % 12] += 0.5 * v; ch[(k / 2 + 1) % 12] += 0.5 * v }
            }
            val m = ch.max() + 1e-9
            for (i in 0 until 12) ch[i] /= m
            ch
        }

        private fun lowerBound(a: DoubleArray, v: Double): Int {
            var lo = 0; var hi = a.size
            while (lo < hi) { val mid = (lo + hi) ushr 1; if (a[mid] < v) lo = mid + 1 else hi = mid }
            return lo
        }

        private fun median(xs: DoubleArray): Double {
            val s = xs.sorted()
            val n = s.size
            return if (n % 2 == 1) s[n / 2] else 0.5 * (s[n / 2 - 1] + s[n / 2])
        }

        fun estimateKey(chroma: Array<DoubleArray>): String {
            val prof = DoubleArray(12)
            for (c in chroma) for (i in 0 until 12) prof[i] += c[i]
            var best = "C"; var bestR = Double.NEGATIVE_INFINITY
            for (root in 0 until 12) for ((name, ref) in listOf("" to MAJOR_PROFILE, "m" to MINOR_PROFILE)) {
                val rolled = DoubleArray(12) { ref[Math.floorMod(it - root, 12)] }
                val r = corr(prof, rolled)
                if (r > bestR) { bestR = r; best = NOTE_NAMES[root] + name }
            }
            return best
        }

        private fun corr(a: DoubleArray, b: DoubleArray): Double {
            val ma = a.average(); val mb = b.average()
            var sab = 0.0; var saa = 0.0; var sbb = 0.0
            for (i in a.indices) { sab += (a[i] - ma) * (b[i] - mb); saa += (a[i] - ma) * (a[i] - ma); sbb += (b[i] - mb) * (b[i] - mb) }
            return sab / kotlin.math.sqrt(saa * sbb + 1e-30)
        }

        fun decode(duration: Double, nfr: Int, cqt: FloatArray, pl: Array<FloatArray>, pm: Array<FloatArray>): Analysis {
            val st = STATES
            val nS = st.labels.size
            val n = pl.size
            // Grid = model frames; step i covers [i*FRAME_SEC, (i+1)*FRAME_SEC) (last one to the end).
            val times = DoubleArray(n) { it * FRAME_SEC }
            val bounds = DoubleArray(n + 1) { if (it < n) times[it] else duration }
            val scores = Array(n) { DoubleArray(nS) }
            val centers = DoubleArray(n) { (it + 0.5) * FRAME_SEC }
            val p = Array(n) { f ->
                val s = DoubleArray(nS)
                for (k in 0 until 170) s[st.largeTo[k]] += pl[f][k].toDouble()
                for (j in 0 until nS) {
                    val fam = pm[f][st.family[j]].toDouble()
                    s[j] = exp((ln(s[j] + 1e-6) + MAJMIN_W * ln(fam + 1e-6)) / (1 + MAJMIN_W))
                }
                s
            }
            val idx = IntArray(n + 1) { min(max(lowerBound(centers, bounds[it]), 0), n) }
            for (i in 0 until n) {
                var a = idx[i]; var b = idx[i + 1]
                if (b <= a) { a = min(lowerBound(centers, times[i]), n - 1); b = a + 1 }
                for (j in 0 until nS) {
                    var acc = 0.0
                    for (f in a until b) acc += p[f][j]
                    scores[i][j] = ln(acc / (b - a) + 1e-6)
                }
            }
            val path = viterbi(scores, STAY)

            // Bass note: median bass chroma (E1-E3) of the CQT frames inside each step.
            val bc = chroma(cqt, nfr, 8, 56)
            val fc = DoubleArray(nfr) { it * Cqt.HOP.toDouble() / Cqt.SR }
            val bIdx = IntArray(n + 1) { lowerBound(fc, bounds[it]) }
            val bn = Array(n) { i ->
                val a = min(bIdx[i], nfr - 1)
                val b = min(max(bIdx[i + 1], a + 1), nfr)
                val v = DoubleArray(12) { pc -> median(DoubleArray(b - a) { bc[a + it][pc] }) }
                val m = v.max() + 1e-9
                DoubleArray(12) { v[it] / m }
            }
            val bassPath = viterbi(Array(n) { i -> DoubleArray(12) { bn[i][it] * 6.0 } }, 0.8)

            val segs = ArrayList<ChordSegment>()
            for (i in 0 until n) {
                var label = st.labels[path[i]]
                val root = st.roots[path[i]]
                if (label != "N") {
                    val b = bassPath[i]
                    if (b != root && bn[i][b] > SLASH_MIN && bn[i][root] < SLASH_ROOT_MAX && isChordTone(label, root, b))
                        label = "$label/${NOTE_NAMES[b]}"
                }
                val s = bounds[i]; val e = bounds[i + 1]
                if (segs.isNotEmpty() && segs.last().chord == label) segs[segs.size - 1] = segs.last().copy(end = e)
                else segs.add(ChordSegment(s, e, label))
            }
            val out = ArrayList<ChordSegment>()
            for (s in segs) {
                if (out.isNotEmpty() && (s.end - s.start < MIN_SEGMENT || out.last().chord == s.chord))
                    out[out.size - 1] = out.last().copy(end = s.end)
                else out.add(s)
            }
            val key = estimateKey(chroma(cqt, nfr, 48, 143))
            return Analysis(duration, key, out)
        }
    }
}
