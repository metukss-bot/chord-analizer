package chordengine

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/** In-place iterative radix-2 complex FFT of one fixed size. */
class Fft(val n: Int) {
    private val levels = Integer.numberOfTrailingZeros(n)
    private val cosT = DoubleArray(n / 2) { cos(2 * PI * it / n) }
    private val sinT = DoubleArray(n / 2) { sin(2 * PI * it / n) }
    private val rev = IntArray(n) { Integer.reverse(it) ushr (32 - levels) }

    init {
        require(n > 1 && n and (n - 1) == 0) { "FFT size must be a power of two" }
    }

    /** Forward transform, X[k] = sum x[j] e^{-2 pi i jk/n}. */
    fun forward(re: DoubleArray, im: DoubleArray) {
        for (i in 0 until n) {
            val j = rev[i]
            if (j > i) {
                var t = re[i]; re[i] = re[j]; re[j] = t
                t = im[i]; im[i] = im[j]; im[j] = t
            }
        }
        var size = 2
        while (size <= n) {
            val half = size / 2
            val step = n / size
            var i = 0
            while (i < n) {
                var k = 0
                for (j in i until i + half) {
                    val l = j + half
                    val c = cosT[k]
                    val s = sinT[k]
                    val tre = re[l] * c + im[l] * s
                    val tim = -re[l] * s + im[l] * c
                    re[l] = re[j] - tre
                    im[l] = im[j] - tim
                    re[j] += tre
                    im[j] += tim
                    k += step
                }
                i += size
            }
            size *= 2
        }
    }
}

/**
 * Constant-Q transform matching librosa.cqt(sr=22050, n_bins=144, bins_per_octave=24,
 * hop_length=2048) as used to train BTC (magnitudes agree to ~1% in log scale).
 * Each bin is a Hann-windowed complex exponential, L1-normalised, applied in the
 * frequency domain through a sparse kernel, then scaled by sqrt(filter length).
 */
object Cqt {
    const val SR = 22050
    const val HOP = 2048
    const val N_BINS = 144
    const val BPO = 24
    const val FMIN = 32.70319566257483 // C1

    private class Kernel(val idx: IntArray, val re: DoubleArray, val im: DoubleArray, val scale: Double)

    private val nfft: Int
    private val kernels: Array<Kernel>
    private val fft: Fft

    init {
        val q = 1.0 / (2.0.pow(1.0 / BPO) - 1)
        val freqs = DoubleArray(N_BINS) { FMIN * 2.0.pow(it.toDouble() / BPO) }
        val lengths = DoubleArray(N_BINS) { q * SR / freqs[it] }
        nfft = 1 shl ceil(ln(lengths.max()) / ln(2.0)).toInt()
        fft = Fft(nfft)
        val half = nfft / 2
        kernels = Array(N_BINS) { b ->
            val n = floor(lengths[b]).toInt()
            val re = DoubleArray(nfft)
            val im = DoubleArray(nfft)
            var l1 = 0.0
            val wr = DoubleArray(n)
            val wi = DoubleArray(n)
            for (j in 0 until n) {
                val t = (j - n / 2).toDouble()
                val w = 0.5 - 0.5 * cos(2 * PI * j / n)
                wr[j] = w * cos(2 * PI * freqs[b] * t / SR)
                wi[j] = w * sin(2 * PI * freqs[b] * t / SR)
                l1 += sqrt(wr[j] * wr[j] + wi[j] * wi[j])
            }
            for (j in 0 until n) {
                // kernel centred on index `half` of the frame buffer
                re[half + j - n / 2] = wr[j] / l1
                im[half + j - n / 2] = wi[j] / l1
            }
            fft.forward(re, im)
            // conj(K)/n, sparsified: keep the largest bins holding 99% of the L1 mass
            val mag = DoubleArray(nfft) { sqrt(re[it] * re[it] + im[it] * im[it]) }
            val order = (0 until nfft).sortedByDescending { mag[it] }
            val total = mag.sum()
            var acc = 0.0
            var m = 0
            while (m < nfft) {
                acc += mag[order[m]]; m++
                if (acc >= total * 0.99) break
            }
            val idx = order.subList(0, m).sorted().toIntArray()
            Kernel(
                idx,
                DoubleArray(m) { re[idx[it]] / nfft },
                DoubleArray(m) { -im[idx[it]] / nfft },
                sqrt(lengths[b]),
            )
        }
    }

    fun framesFor(samples: Int) = 1 + samples / HOP

    /**
     * CQT magnitudes of one chunk, written to out[(frameOffset + i) * N_BINS + bin].
     * Two real frames share one complex FFT.
     */
    private fun chunk(seg: FloatArray, out: FloatArray, frameOffset: Int) {
        val nfr = framesFor(seg.size)
        val half = nfft / 2
        val re = DoubleArray(nfft)
        val im = DoubleArray(nfft)
        var i = 0
        while (i < nfr) {
            val second = i + 1 < nfr
            for (j in 0 until nfft) {
                val s0 = i * HOP - half + j
                re[j] = if (s0 in seg.indices) seg[s0].toDouble() else 0.0
                val s1 = s0 + HOP
                im[j] = if (second && s1 in seg.indices) seg[s1].toDouble() else 0.0
            }
            fft.forward(re, im)
            for (b in 0 until N_BINS) {
                val k = kernels[b]
                var ar = 0.0; var ai = 0.0; var br = 0.0; var bi = 0.0
                for (t in k.idx.indices) {
                    val f = k.idx[t]
                    val g = (nfft - f) and (nfft - 1)
                    // A[f] = (Z[f] + conj Z[n-f]) / 2 ; B[f] = (Z[f] - conj Z[n-f]) / 2i
                    val zr = re[f]; val zi = im[f]; val cr = re[g]; val ci = -im[g]
                    val xar = 0.5 * (zr + cr); val xai = 0.5 * (zi + ci)
                    val xbr = 0.5 * (zi - ci); val xbi = -0.5 * (zr - cr)
                    val kr = k.re[t]; val ki = k.im[t]
                    ar += xar * kr - xai * ki; ai += xar * ki + xai * kr
                    br += xbr * kr - xbi * ki; bi += xbr * ki + xbi * kr
                }
                out[(frameOffset + i) * N_BINS + b] = (sqrt(ar * ar + ai * ai) * k.scale).toFloat()
                if (second) out[(frameOffset + i + 1) * N_BINS + b] = (sqrt(br * br + bi * bi) * k.scale).toFloat()
            }
            i += 2
        }
    }

    /**
     * Whole signal (22.05 kHz mono) in 10 s chunks, exactly like the BTC training code.
     * Returns (frames, magnitudes[frame * 144 + bin]).
     */
    fun compute(y: FloatArray, threads: Int = Runtime.getRuntime().availableProcessors(),
                progress: ((Float) -> Unit)? = null): Pair<Int, FloatArray> {
        val chunkLen = SR * 10
        val starts = (0 until max(y.size, 1) step chunkLen).toList()
        val segs = starts.map { s ->
            val seg = y.copyOfRange(s, min(s + chunkLen, y.size))
            if (seg.size < 2 * HOP) seg.copyOf(2 * HOP) else seg
        }
        val offsets = IntArray(segs.size + 1)
        for (c in segs.indices) offsets[c + 1] = offsets[c] + framesFor(segs[c].size)
        val out = FloatArray(offsets.last() * N_BINS)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(max(1, threads))
        val done = java.util.concurrent.atomic.AtomicInteger()
        try {
            val futures = segs.indices.map { c ->
                pool.submit {
                    chunk(segs[c], out, offsets[c])
                    progress?.invoke(done.incrementAndGet().toFloat() / segs.size)
                }
            }
            futures.forEach { it.get() }
        } finally {
            pool.shutdown()
        }
        return offsets.last() to out
    }
}

/** Windowed-sinc resampler (Blackman window), mono float. */
object Resampler {
    fun resample(x: FloatArray, inRate: Int, outRate: Int, halfTaps: Int = 24): FloatArray {
        if (inRate == outRate) return x
        val ratio = outRate.toDouble() / inRate
        val fc = min(1.0, ratio) * 0.97          // cutoff relative to input Nyquist
        val width = ceil(halfTaps / fc).toInt()
        val outLen = floor(x.size * ratio).toInt()
        val y = FloatArray(outLen)
        val g = gcd(inRate, outRate)
        val period = outRate / g                 // output phases repeat with this period
        val tableable = period <= 4096
        val table: Array<DoubleArray>? = if (tableable) Array(period) { ph ->
            val t = ph.toDouble() * inRate / outRate
            val frac = t - floor(t)
            DoubleArray(2 * width + 1) { k -> tap(k - width - frac, fc, width) }
        } else null
        for (n in 0 until outLen) {
            val t = n.toDouble() * inRate / outRate
            val c = floor(t).toInt()
            var acc = 0.0
            val w = table?.get(n % period)
            for (k in 0..2 * width) {
                val j = c - width + k
                if (j < 0 || j >= x.size) continue
                acc += x[j] * (w?.get(k) ?: tap(j - t, fc, width))
            }
            y[n] = acc.toFloat()
        }
        return y
    }

    private fun tap(d: Double, fc: Double, width: Int): Double {
        if (abs(d) > width) return 0.0
        val s = if (d == 0.0) 1.0 else sin(PI * fc * d) / (PI * fc * d)
        val u = (d + width) / (2.0 * width)
        val win = 0.42 - 0.5 * cos(2 * PI * u) + 0.08 * cos(4 * PI * u)
        return fc * s * win
    }

    private tailrec fun gcd(a: Int, b: Int): Int = if (b == 0) a else gcd(b, a % b)
}
