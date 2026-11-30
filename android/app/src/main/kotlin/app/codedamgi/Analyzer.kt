package app.codedamgi

import android.content.Context
import android.media.AudioFormat
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import chordengine.Analysis
import chordengine.ChordEngine
import java.nio.ByteOrder

/** Decodes a song on the phone and runs the chord engine; results are cached per item. */
object Analyzer {
    const val MAX_SECONDS = 20 * 60

    @Volatile private var engine: ChordEngine? = null

    private fun engine(context: Context): ChordEngine = engine ?: synchronized(this) {
        engine ?: ChordEngine(
            context.assets.open("btc_large.onnx").use { it.readBytes() },
            context.assets.open("btc_majmin.onnx").use { it.readBytes() },
        ).also { engine = it }
    }

    fun cached(store: LibraryStore, item: Item): Analysis? = try {
        store.analysisFile(item.id).takeIf { it.exists() }?.let { Analysis.fromJson(it.readText()) }
    } catch (e: Exception) {
        null
    }

    /** Blocking. progress 0..1. */
    fun analyze(context: Context, store: LibraryStore, item: Item, progress: (Float) -> Unit): Analysis {
        progress(0f)
        val (pcm, rate) = decodeMono(context, Uri.parse(item.uri)) { progress(0.3f * it) }
        val res = engine(context).analyze(pcm, rate) { progress(0.3f + 0.7f * it) }
        store.analysisFile(item.id).writeText(res.toJson())
        progress(1f)
        return res
    }

    /** Whole audio track -> mono float samples (first MAX_SECONDS only). */
    fun decodeMono(context: Context, uri: Uri, progress: (Float) -> Unit): Pair<FloatArray, Int> {
        val ex = MediaExtractor()
        ex.setDataSource(context, uri, null)
        try {
            val track = (0 until ex.trackCount).firstOrNull {
                ex.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
            } ?: error("이 파일에는 소리가 없어요")
            ex.selectTrack(track)
            val fmt = ex.getTrackFormat(track)
            val durUs = if (fmt.containsKey(MediaFormat.KEY_DURATION)) fmt.getLong(MediaFormat.KEY_DURATION) else 0L
            val codec = MediaCodec.createDecoderByType(fmt.getString(MediaFormat.KEY_MIME)!!)
            codec.configure(fmt, null, null, 0)
            codec.start()
            var rate = fmt.getInteger(MediaFormat.KEY_SAMPLE_RATE)
            var channels = fmt.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
            var encoding = AudioFormat.ENCODING_PCM_16BIT
            var out = FloatArray(rate * 60 * 4)
            var n = 0
            var inputDone = false
            val info = MediaCodec.BufferInfo()
            try {
                while (true) {
                    if (!inputDone) {
                        val i = codec.dequeueInputBuffer(10_000)
                        if (i >= 0) {
                            val buf = codec.getInputBuffer(i)!!
                            val size = ex.readSampleData(buf, 0)
                            if (size < 0 || n >= rate * MAX_SECONDS) {
                                codec.queueInputBuffer(i, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                                inputDone = true
                            } else {
                                codec.queueInputBuffer(i, 0, size, ex.sampleTime, 0)
                                if (durUs > 0) progress((ex.sampleTime.toFloat() / durUs).coerceIn(0f, 1f))
                                ex.advance()
                            }
                        }
                    }
                    val o = codec.dequeueOutputBuffer(info, 10_000)
                    if (o == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                        val f = codec.outputFormat
                        rate = f.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                        channels = f.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                        if (f.containsKey(MediaFormat.KEY_PCM_ENCODING)) encoding = f.getInteger(MediaFormat.KEY_PCM_ENCODING)
                    } else if (o >= 0) {
                        val buf = codec.getOutputBuffer(o)!!.order(ByteOrder.nativeOrder())
                        buf.position(info.offset)
                        buf.limit(info.offset + info.size)
                        val frames = if (encoding == AudioFormat.ENCODING_PCM_FLOAT) info.size / 4 / channels
                        else info.size / 2 / channels
                        if (n + frames > out.size) out = out.copyOf(maxOf(out.size * 2, n + frames))
                        if (encoding == AudioFormat.ENCODING_PCM_FLOAT) {
                            val fb = buf.asFloatBuffer()
                            for (k in 0 until frames) {
                                var s = 0f
                                for (c in 0 until channels) s += fb.get()
                                out[n + k] = s / channels
                            }
                        } else {
                            val sb = buf.asShortBuffer()
                            for (k in 0 until frames) {
                                var s = 0f
                                for (c in 0 until channels) s += sb.get() / 32768f
                                out[n + k] = s / channels
                            }
                        }
                        n += frames
                        codec.releaseOutputBuffer(o, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) break
                    }
                }
            } finally {
                codec.stop()
                codec.release()
            }
            if (n == 0) error("소리를 읽지 못했어요")
            return out.copyOf(minOf(n, rate * MAX_SECONDS)) to rate
        } finally {
            ex.release()
        }
    }
}
