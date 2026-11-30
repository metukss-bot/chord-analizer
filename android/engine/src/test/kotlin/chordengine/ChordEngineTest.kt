package chordengine

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.sin
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ChordEngineTest {
    private fun engine(): ChordEngine {
        val dir = File(System.getProperty("models"))
        return ChordEngine(File(dir, "btc_large.onnx").readBytes(), File(dir, "btc_majmin.onnx").readBytes())
    }

    /** Piano-ish tones: a few harmonics with decay, per note. */
    private fun synth(sr: Int, chords: List<IntArray>, secEach: Double): FloatArray {
        val per = (sr * secEach).toInt()
        val y = FloatArray(per * chords.size)
        chords.forEachIndexed { c, notes ->
            for (m in notes) {
                val f = 440.0 * Math.pow(2.0, (m - 69) / 12.0)
                for (i in 0 until per) {
                    val t = i.toDouble() / sr
                    var v = 0.0
                    for (h in 1..4) v += sin(2 * PI * f * h * t) / (h * h)
                    y[c * per + i] += (0.15 * v * Math.exp(-1.5 * (t % 1.0))).toFloat()
                }
            }
        }
        return y
    }

    @Test
    fun fftMatchesDft() {
        val n = 64
        val re = DoubleArray(n) { sin(0.3 * it) + 0.1 * it }
        val im = DoubleArray(n) { 0.05 * it * it % 3 }
        val r0 = re.copyOf(); val i0 = im.copyOf()
        Fft(n).forward(re, im)
        for (k in 0 until n) {
            var sr = 0.0; var si = 0.0
            for (j in 0 until n) {
                val a = -2 * PI * j * k / n
                sr += r0[j] * Math.cos(a) - i0[j] * Math.sin(a)
                si += r0[j] * Math.sin(a) + i0[j] * Math.cos(a)
            }
            assertTrue(Math.abs(sr - re[k]) < 1e-9 && Math.abs(si - im[k]) < 1e-9)
        }
    }

    @Test
    fun recognisesSimpleProgression() {
        // C - G - Am - F, two seconds each, with the root an octave below in the bass.
        val prog = listOf(intArrayOf(48, 60, 64, 67), intArrayOf(43, 59, 62, 67), intArrayOf(45, 60, 64, 69), intArrayOf(41, 60, 65, 69))
        val y = synth(44100, prog + prog, 2.0)
        val res = engine().use { it.analyze(y, 44100) }
        println(res.toJson())
        fun at(t: Double) = res.chords.first { t >= it.start && t < it.end }.chord
        assertEquals(listOf("C", "G", "Am", "F"), listOf(1.0, 3.0, 5.0, 7.0).map(::at))
        assertEquals(res.toJson(), Analysis.fromJson(res.toJson()).toJson())
    }

    /** -Paudio=<file.f32> : raw float32 little-endian mono; rate from <file>.rate (default 44100). */
    @Test
    fun analyzeFileIfGiven() {
        val path = System.getProperty("audio") ?: return
        val bytes = File(path).readBytes()
        val fb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer()
        val y = FloatArray(fb.remaining()).also { fb.get(it) }
        val rate = File("$path.rate").takeIf { it.exists() }?.readText()?.trim()?.toInt() ?: 44100
        val t0 = System.currentTimeMillis()
        val res = engine().use { it.analyze(y, rate) }
        println("analysis took ${System.currentTimeMillis() - t0} ms, key=${res.key}, ${res.chords.size} chords")
        File("$path.json").writeText(res.toJson())
    }
}
